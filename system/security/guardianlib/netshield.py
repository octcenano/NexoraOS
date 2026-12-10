"""Nexora NetShield: inspeccion pasiva de trafico (implementacion propia).

Inspirada en las capacidades de analisis de Suricata, sin su codigo:
- Lector pcap propio segun la especificacion publica del formato pcap
  (libpcap: magic a1b2c3d4 y variantes, Ethernet/IPv4/IPv6/TCP/UDP).
- Motor de reglas propio (.nrule tipo "netshield") con importador PARCIAL
  de reglas Suricata (ver rules.py y rules/README.md).
- Deteccion de anomalias: escaneo de puertos y barridos.
- Alertas estructuradas en el esquema comun de eventos de Guardian.

Solo inspeccion pasiva: lee paquetes (fichero pcap o AF_PACKET en modo
silencioso) y no altera ni redirige trafico. Sin funciones ofensivas.
"""
import socket
import struct
from pathlib import Path

from .events import make_event

LINKTYPE_ETHERNET = 1

PCAP_MAGICS = {
    # bytes del magic tal cual aparecen en el fichero -> endianness
    b"\xa1\xb2\xc3\xd4": (">", False),   # escrito por maquina big-endian
    b"\xd4\xc3\xb2\xa1": ("<", False),   # escrito por maquina little-endian
    b"\xa1\xb2\x3c\x4d": (">", True),    # big-endian, nanosegundos
    b"\x4d\x3c\xb2\xa1": ("<", True),    # little-endian, nanosegundos
}


class PcapError(ValueError):
    pass


def read_pcap(path):
    """Generador de (ts, frame_bytes) sobre un fichero pcap estandar."""
    data = Path(path).read_bytes()
    if len(data) < 24:
        raise PcapError("pcap demasiado corto")
    magic = data[:4]
    if magic not in PCAP_MAGICS:
        raise PcapError("magic pcap desconocido: %s" % magic.hex())
    endian, nano = PCAP_MAGICS[magic]
    linktype = struct.unpack(endian + "I", data[20:24])[0]
    if linktype != LINKTYPE_ETHERNET:
        raise PcapError("linktype %d sin soporte (solo Ethernet)" % linktype)
    offset = 24
    while offset + 16 <= len(data):
        ts_sec, ts_frac, incl_len, _orig = struct.unpack(
            endian + "IIII", data[offset:offset + 16])
        offset += 16
        if incl_len > 262144 or offset + incl_len > len(data):
            raise PcapError("registro pcap corrupto en offset %d" % offset)
        ts = ts_sec + (ts_frac / 1e9 if nano else ts_frac / 1e6)
        yield ts, data[offset:offset + incl_len]
        offset += incl_len


def parse_ethernet(frame):
    if len(frame) < 14:
        return None
    ethertype = struct.unpack("!H", frame[12:14])[0]
    payload = frame[14:]
    while ethertype in (0x8100, 0x88a8) and len(payload) >= 4:  # VLAN 802.1Q
        ethertype = struct.unpack("!H", payload[2:4])[0]
        payload = payload[4:]
    return ethertype, payload


def parse_ip(payload):
    if not payload:
        return None
    version = payload[0] >> 4
    if version == 4 and len(payload) >= 20:
        ihl = (payload[0] & 0x0F) * 4
        if ihl < 20 or len(payload) < ihl:
            return None
        proto = payload[9]
        src = socket.inet_ntop(socket.AF_INET, payload[12:16])
        dst = socket.inet_ntop(socket.AF_INET, payload[16:20])
        return 4, proto, src, dst, payload[ihl:]
    if version == 6 and len(payload) >= 40:
        proto = payload[6]  # sin cabeceras de extension (limitacion declarada)
        src = socket.inet_ntop(socket.AF_INET6, payload[8:24])
        dst = socket.inet_ntop(socket.AF_INET6, payload[24:40])
        return 6, proto, src, dst, payload[40:]
    return None


def parse_transport(proto, data):
    """Devuelve (sport, dport, flags, payload) para TCP/UDP."""
    if proto == 6 and len(data) >= 20:  # TCP
        sport, dport = struct.unpack("!HH", data[:4])
        flags = data[13]
        doff = (data[12] >> 4) * 4
        return sport, dport, flags, data[doff:]
    if proto == 17 and len(data) >= 8:  # UDP
        sport, dport = struct.unpack("!HH", data[:4])
        return sport, dport, 0, data[8:]
    return None


class Packet:
    __slots__ = ("ts", "src", "dst", "proto", "sport", "dport", "flags", "payload")

    def __init__(self, ts, src, dst, proto, sport, dport, flags, payload):
        self.ts, self.src, self.dst = ts, src, dst
        self.proto, self.sport, self.dport = proto, sport, dport
        self.flags, self.payload = flags, payload


def decode_frame(ts, frame):
    eth = parse_ethernet(frame)
    if not eth:
        return None
    ip = parse_ip(eth[1])
    if not ip:
        return None
    version, proto, src, dst, rest = ip
    tp = parse_transport(proto, rest)
    if not tp:
        return None
    sport, dport, flags, payload = tp
    return Packet(ts, src, dst, "tcp" if proto == 6 else "udp", sport, dport,
                  flags, payload)


def hex_to_bytes(hexstr):
    return bytes.fromhex(hexstr.replace(" ", "").replace("|", ""))


class NetShieldRules:
    def __init__(self, rules):
        self.rules = []
        for rule in rules:
            compiled = dict(rule)
            if rule.get("hex"):
                compiled["_hex"] = hex_to_bytes(rule["hex"])
            if rule.get("content"):
                compiled["_content"] = rule["content"].encode("latin-1", "replace")
            self.rules.append(compiled)

    def match(self, pkt):
        """Devuelve las reglas que casan con el paquete (inspeccion pasiva)."""
        hits = []
        for rule in self.rules:
            proto = rule.get("proto", "any")
            if proto != "any" and proto != pkt.proto:
                continue
            dport = rule.get("dst_port", "any")
            if dport != "any" and pkt.dport != int(dport):
                continue
            sport = rule.get("src_port", "any")
            if sport != "any" and pkt.sport != int(sport):
                continue
            needle = rule.get("_hex") or rule.get("_content")
            if needle and needle not in pkt.payload:
                continue
            hits.append(rule)
        return hits


class AnomalyDetector:
    """Anomalias basicas: escaneo de puertos (SYN a muchos puertos) y barrido."""

    def __init__(self, syn_ports_threshold=15, sweep_threshold=30, window=60):
        self.syn_threshold = syn_ports_threshold
        self.sweep_threshold = sweep_threshold
        self.window = window
        self._syn = {}
        self._contacts = {}

    def _prune(self, table, now):
        for key in list(table):
            table[key] = [e for e in table[key] if now - (e[0] if isinstance(e, tuple) else e) <= self.window]
            if not table[key]:
                del table[key]

    def observe(self, pkt, ts=None):
        now = pkt.ts if ts is None else ts
        alerts = []
        flags = pkt.flags or 0
        if flags & 0x02 and not flags & 0x10:  # SYN sin ACK
            self._syn.setdefault(pkt.src, []).append((now, pkt.dport))
            self._prune(self._syn, now)
            ports = {p for _, p in self._syn.get(pkt.src, [])}
            if len(ports) >= self.syn_threshold:
                self._syn[pkt.src] = []
                alerts.append(("port_scan", "high",
                               "escaneo SYN: %d puertos distintos" % len(ports)))
        self._contacts.setdefault(pkt.src, []).append((now, pkt.dst))
        self._prune(self._contacts, now)
        dsts = {d for _, d in self._contacts.get(pkt.src, [])}
        if len(dsts) >= self.sweep_threshold:
            self._contacts[pkt.src] = []
            alerts.append(("sweep", "medium",
                           "barrido de hosts: %d destinos distintos" % len(dsts)))
        return alerts


class NetShieldEngine:
    def __init__(self, rules, on_event=None, anomaly=None):
        self.rules = NetShieldRules(rules)
        self.on_event = on_event
        self.anomaly = anomaly if anomaly is not None else AnomalyDetector()
        self.stats = {"packets": 0, "rule_hits": 0, "alerts": 0}

    def process_packet(self, pkt):
        self.stats["packets"] += 1
        events = []
        for rule in self.rules.match(pkt):
            self.stats["rule_hits"] += 1
            ev = make_event("netshield", "rule_match", rule.get("severity", "medium"),
                            {"ip": pkt.src, "port": pkt.dport, "proto": pkt.proto},
                            summary=rule.get("msg") or "regla %s" % rule.get("name"),
                            meta={"rule": rule.get("name"), "dst": pkt.dst,
                                  "src_port": pkt.sport})
            events.append(ev)
        for kind, severity, summary in self.anomaly.observe(pkt):
            self.stats["alerts"] += 1
            ev = make_event("netshield", kind, severity, {"ip": pkt.src},
                            summary=summary)
            events.append(ev)
        for ev in events:
            if self.on_event:
                self.on_event(ev)
        return events

    def process_pcap(self, path):
        events = []
        for ts, frame in read_pcap(path):
            pkt = decode_frame(ts, frame)
            if pkt:
                events.extend(self.process_packet(pkt))
        return events
