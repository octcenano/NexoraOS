"""Tests de la suite Nexora Guardian.

Cubre: esquema de eventos y bus, riesgo, decisiones y niveles, Failguard
(incremental, ventanas, confianza, caducidad), Crowd (reputacion, feeds
seguros, consentimiento), NetShield (pcap, reglas, anomalias), Guardian Core
(dedup, correlacion, niveles, reversion), reglas e importadores parciales.
"""

import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SECURITY = REPO / "system" / "security"
sys.path.insert(0, str(SECURITY))

from guardianlib import rules as rules_mod  # noqa: E402
from guardianlib.core import GuardianCore, system_class  # noqa: E402
from guardianlib.crowd import (Consent, CrowdEngine, FeedClient,  # noqa: E402
                               ReputationCache, is_disallowed_indicator,
                               parse_feed)
from guardianlib.decisions import (LEVEL_ALERT, LEVEL_CORRELATE,  # noqa: E402
                                   LEVEL_CONFIRM, LEVEL_OBSERVE,
                                   LEVEL_REVERT, LEVEL_RESTRICT,
                                   DecisionLog, Enforcement, evaluate_level)
from guardianlib.events import EventBus, dedup_key, make_event  # noqa: E402
from guardianlib.failguard import (FailguardEngine, LogTail,  # noqa: E402
                                   TrustList, Window)
from guardianlib.netshield import (NetShieldEngine, Packet,  # noqa: E402
                                   PcapError, decode_frame, read_pcap)
from guardianlib.risk import (EXTERNAL_CAP, RESTRICT_RISK,  # noqa: E402
                              external_only_reaches_restrict, score_event)


class FakeEnforcement(Enforcement):
    """Sustituto determinista para pruebas: sin nft real."""

    def __init__(self):
        self.banned = {}
        self.apply_calls = 0
        self.revert_calls = 0

    def available(self):
        return True

    def apply(self, ip, ttl):
        self.apply_calls += 1
        self.banned[ip] = ttl
        return True, "fake"

    def revert(self, ip):
        self.revert_calls += 1
        self.banned.pop(ip, None)
        return True, "fake"


class TestEvents(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_event_schema(self):
        ev = make_event("failguard", "auth_failure", "medium",
                        {"ip": "1.2.3.4", "user": "root"}, summary="x")
        for field in ("id", "ts", "source", "kind", "severity", "subject",
                      "summary", "raw", "meta"):
            self.assertIn(field, ev)
        self.assertEqual(len(ev["id"]), 24)
        with self.assertRaises(ValueError):
            make_event("x", "y", "tremenda", {})

    def test_dedup_identity(self):
        a = make_event("failguard", "auth_failure", "medium", {"ip": "1.2.3.4"})
        b = make_event("failguard", "auth_failure", "high", {"ip": "1.2.3.4"})
        self.assertEqual(a["id"], b["id"])  # mismo hecho repetido
        c = make_event("failguard", "auth_failure", "medium", {"ip": "5.6.7.8"})
        self.assertNotEqual(a["id"], c["id"])

    def test_dedup_key(self):
        ev = make_event("s", "auth_failure", "medium", {"ip": "1.2.3.4"})
        self.assertEqual(dedup_key(ev), "auth_failure:1.2.3.4")

    def test_bus_roundtrip_and_cursor(self):
        bus = EventBus(self.tmp)
        ev = make_event("netshield", "port_scan", "high", {"ip": "9.9.9.9"})
        bus.publish(ev)
        events, size = bus.read()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["id"], ev["id"])
        # consumo incremental: sin eventos nuevos
        events2, size2 = bus.read(after_byte=size)
        self.assertEqual((events2, size2), ([], size))
        self.assertTrue(bus.rotate(max_bytes=10))


class TestRisk(unittest.TestCase):
    def test_base_and_repetition(self):
        ev = make_event("failguard", "auth_failure", "medium", {"ip": "1.1.1.1"})
        self.assertEqual(score_event(ev, occurrences=1), 35)
        self.assertEqual(score_event(ev, occurrences=4), 65)

    def test_external_cap(self):
        ev = make_event("crowd", "intel_hit", "critical", {"ip": "1.1.1.1"},
                        meta={"intel_score": 999})
        score = score_event(ev, intel_score=999)
        self.assertLessEqual(score, 100)
        self.assertLessEqual(score - 85, EXTERNAL_CAP + 30)  # tope de intel

    def test_external_never_reaches_restrict_alone(self):
        self.assertFalse(external_only_reaches_restrict(score=100,
                                                       intel_score=25,
                                                       occurrences=1))
        self.assertTrue(external_only_reaches_restrict(score=100,
                                                       intel_score=0,
                                                       occurrences=3))

    def test_correlation_bonus(self):
        ev = make_event("netshield", "port_scan", "medium", {"ip": "1.1.1.1"})
        self.assertEqual(score_event(ev) + 20, score_event(ev, correlated=True))


class TestLevels(unittest.TestCase):
    def test_low_score_observes(self):
        self.assertEqual(evaluate_level(10, local_evidence=True,
                                        occurrences=1, correlated=False),
                         LEVEL_OBSERVE)

    def test_restrict_requires_local_evidence_and_repetition(self):
        self.assertEqual(evaluate_level(RESTRICT_RISK, local_evidence=True,
                                        occurrences=4, correlated=False),
                         LEVEL_RESTRICT)
        self.assertNotEqual(evaluate_level(RESTRICT_RISK, local_evidence=False,
                                           occurrences=1, correlated=False),
                            LEVEL_RESTRICT)

    def test_correlation_beats_plain_alert(self):
        self.assertEqual(evaluate_level(50, local_evidence=True, occurrences=1,
                                        correlated=True), LEVEL_CORRELATE)


class TestDecisions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log = DecisionLog(self.tmp)

    def test_record_and_read(self):
        entry = self.log.record(LEVEL_RESTRICT, {"ip": "1.2.3.4"}, "prueba",
                                ttl=100, enforced=False)
        self.assertEqual(entry["level_name"], "restriccion")
        self.assertEqual(len(self.log.read()), 1)
        self.assertEqual(len(self.log.active_restrictions()), 1)

    def test_active_restrictions_expire(self):
        self.log.record(LEVEL_RESTRICT, {"ip": "1.2.3.4"}, "prueba", ttl=50,
                        ts=1000)
        self.assertEqual(len(self.log.active_restrictions(now=1020)), 1)
        self.assertEqual(self.log.active_restrictions(now=1060), [])

    def test_latest_restrictions_per_subject(self):
        self.log.record(LEVEL_RESTRICT, {"ip": "1.2.3.4"}, "a", ttl=10, ts=1000)
        self.log.record(LEVEL_RESTRICT, {"ip": "1.2.3.4"}, "b", ttl=100, ts=1050)
        active = self.log.active_restrictions(now=1055)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["reason"], "b")


class FakeTail:
    """LogTail determinista: lines ya preparadas."""

    def __init__(self, lines):
        self.lines = lines
        self.read_done = False

    def read_new_lines(self):
        if self.read_done:
            return []
        self.read_done = True
        return list(self.lines)


class TestFailguard(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_logtail_incremental(self):
        log = self.tmp / "auth.log"
        log.write_text("linea1\nlinea2\n", encoding="utf-8")
        tail = LogTail(log, self.tmp / "offset")
        self.assertEqual(tail.read_new_lines(), ["linea1", "linea2"])
        self.assertEqual(tail.read_new_lines(), [])
        with open(log, "a", encoding="utf-8") as fh:
            fh.write("linea3\n")
        self.assertEqual(tail.read_new_lines(), ["linea3"])

    def test_logtail_truncation_resets(self):
        log = self.tmp / "auth.log"
        log.write_text("a" * 100 + "\n", encoding="utf-8")
        tail = LogTail(log, self.tmp / "offset")
        tail.read_new_lines()
        log.write_text("nuevo\n", encoding="utf-8")  # rotacion/truncado
        self.assertEqual(tail.read_new_lines(), ["nuevo"])

    def test_window_counts_within_sliding_window(self):
        window = Window(100)
        subject = {"ip": "1.2.3.4"}
        self.assertEqual(window.add(subject, ts=0), 1)
        self.assertEqual(window.add(subject, ts=50), 2)
        self.assertEqual(window.add(subject, ts=200), 1)  # fuera de ventana

    def test_threshold_triggers_restriction(self):
        enforce = FakeEnforcement()
        rule = {"type": "failguard", "name": "t", "threshold": 3, "window": 600,
                "ban_seconds": 120,
                "pattern": r"Failed password .* from (?P<ip>[0-9a-fA-F.:]+)"}
        engine = FailguardEngine([rule], self.tmp, enforce=enforce)
        lines = ["Failed password for root from 9.9.9.9"] * 4
        for i, line in enumerate(lines):
            engine.process_line(rule, line, ts=1000 + i)
        self.assertEqual(enforce.banned.get("9.9.9.9"), 120)
        restrict = [d for d in engine.decisions.read()
                    if d["level"] == LEVEL_RESTRICT]
        self.assertEqual(len(restrict), 1)
        self.assertTrue(restrict[0]["enforced"])

    def test_under_threshold_no_restriction(self):
        enforce = FakeEnforcement()
        rule = {"type": "failguard", "name": "t", "threshold": 10, "window": 600,
                "ban_seconds": 120,
                "pattern": r"Failed password .* from (?P<ip>[0-9a-fA-F.:]+)"}
        engine = FailguardEngine([rule], self.tmp, enforce=enforce)
        for i in range(3):
            engine.process_line(rule, "Failed password from 9.9.9.9", ts=i)
        self.assertEqual(enforce.apply_calls, 0)

    def test_trust_list_excludes(self):
        trust = TrustList(["192.168.1.0/24", "operador"])
        self.assertTrue(trust.allows({"ip": "192.168.1.50"}))
        self.assertTrue(trust.allows({"user": "operador"}))
        self.assertFalse(trust.allows({"ip": "8.8.8.8"}))
        rule = {"type": "failguard", "name": "t", "threshold": 1, "window": 60,
                "ban_seconds": 60,
                "pattern": r"Failed password .* from (?P<ip>[0-9a-fA-F.:]+)"}
        engine = FailguardEngine([rule], self.tmp, enforce=FakeEnforcement())
        for i in range(5):
            engine.process_line(rule, "Failed password from 192.168.1.50", ts=i)
        self.assertEqual(len(engine.decisions.read()), 0)

    def test_expiry_and_reversion(self):
        enforce = FakeEnforcement()
        rule = {"type": "failguard", "name": "t", "threshold": 1, "window": 60,
                "ban_seconds": 50,
                "pattern": r"Failed password .* from (?P<ip>[0-9a-fA-F.:]+)"}
        engine = FailguardEngine([rule], self.tmp, enforce=enforce)
        engine.process_line(rule, "Failed password for root from 8.8.4.4", ts=1000)
        self.assertIn("8.8.4.4", enforce.banned)
        reverted = engine.expire(now=1100)
        self.assertEqual(len(reverted), 1)
        self.assertEqual(reverted[0]["level"], LEVEL_REVERT)
        self.assertNotIn("8.8.4.4", enforce.banned)

    def test_poll_reads_incrementally(self):
        log = self.tmp / "app.log"
        rule = {"type": "failguard", "name": "app", "path": str(log),
                "threshold": 2, "window": 600, "ban_seconds": 100,
                "pattern": r"auth fail user=(?P<user>\S+)"}
        engine = FailguardEngine([rule], self.tmp, enforce=FakeEnforcement())
        log.write_text("auth fail user=bob\nauth fail user=bob\n",
                       encoding="utf-8")
        events = engine.poll(ts=10)
        self.assertEqual(len(events), 2)
        restrict = [d for d in engine.decisions.read()
                    if d["level"] == LEVEL_RESTRICT]
        self.assertEqual(len(restrict), 1)
        # segundo ciclo no repite decisiones
        self.assertEqual(engine.poll(ts=20), [])
        self.assertEqual(len([d for d in engine.decisions.read()
                              if d["level"] == LEVEL_RESTRICT]), 1)


class FakeResponse:
    def __init__(self, data):
        self._data = data

    def read(self, n=-1):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TestCrowd(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_private_indicators_rejected(self):
        self.assertTrue(is_disallowed_indicator("127.0.0.1"))
        self.assertTrue(is_disallowed_indicator("192.168.1.1"))
        self.assertFalse(is_disallowed_indicator("93.184.216.34"))
        cache = ReputationCache(self.tmp / "rep.json")
        self.assertFalse(cache.add("127.0.0.1", 90, "test"))
        self.assertIsNone(cache.lookup("127.0.0.1"))

    def test_reputation_decay_and_ttl(self):
        cache = ReputationCache(self.tmp / "rep.json")
        cache.add("8.8.8.8", 80, "test", ts=1000, ttl=500)
        rep = cache.lookup("8.8.8.8", now=1100)
        self.assertLessEqual(rep["score"], 80)
        self.assertGreater(rep["score"], 0)
        self.assertIsNone(cache.lookup("8.8.8.8", now=2000))  # caducado

    def test_feed_client_security(self):
        client = FeedClient(allowed_hosts={"lists.example.test"})
        data, err = client.fetch("http://lists.example.test/x")
        self.assertIsNone(data)
        data, err = client.fetch("https://evil.test/x")
        self.assertIsNone(data)
        self.assertIn("no autorizado", err)

    def test_feed_sha256_verification(self):
        payload = b"1.2.3.4\n5.6.7.8\n"
        import hashlib
        digest = hashlib.sha256(payload).hexdigest()
        client = FeedClient(allowed_hosts={"lists.example.test"},
                            opener=lambda url: FakeResponse(payload))
        data, err = client.fetch("https://lists.example.test/feed",
                                 expected_sha256=digest)
        self.assertEqual(data, payload)
        data, err = client.fetch("https://lists.example.test/feed",
                                 expected_sha256="0" * 64)
        self.assertIsNone(data)
        self.assertIn("sha256", err)

    def test_parse_feed(self):
        indicators, err = parse_feed(b"# comment\n1.2.3.4\n5.6.7.8 junk\n")
        self.assertEqual(indicators, ["1.2.3.4", "5.6.7.8"])
        self.assertEqual(err, "")

    def test_consent_gates_sharing(self):
        consent = Consent(self.tmp / "consent.json")
        engine = CrowdEngine(self.tmp, consent_path=consent.path)
        engine.cache.add("9.9.9.9", 90, "local", ts=1000, ttl=10000)
        out, err = engine.share_export(self.tmp / "shared.json")
        self.assertIsNone(out)
        consent.grant(True)
        out, err = engine.share_export(self.tmp / "shared.json")
        self.assertEqual(len(out), 1)
        self.assertEqual(json.loads((self.tmp / "shared.json").read_text())
                         ["shared"][0]["indicator"], "9.9.9.9")

    def test_intel_hit_never_restricts(self):
        enforce = FakeEnforcement()
        engine = CrowdEngine(self.tmp)
        engine.cache.add("6.6.6.6", 90, "feed-test", ttl=100000)
        ev = engine.check_indicator("6.6.6.6", {"ip": "6.6.6.6"})
        self.assertEqual(ev["source"], "crowd")
        levels = [d["level"] for d in engine.decisions.read()]
        self.assertNotIn(LEVEL_RESTRICT, levels)
        self.assertEqual(enforce.apply_calls, 0)

    def test_scenario_triggers(self):
        engine = CrowdEngine(self.tmp, scenarios=[{
            "type": "scenario", "name": "many-ips", "window": 100,
            "threshold": 3, "conditions": [{"field": "ip", "value": "*"}]}])
        for i in range(3):
            ev = make_event("failguard", "auth_failure", "medium",
                            {"ip": "10.0.0.%d" % i})
            engine.process_event(ev, ts=1000 + i)
        scenarios = [d for d in engine.decisions.read()
                     if d.get("meta", {}).get("scenario") == "many-ips"]
        self.assertEqual(len(scenarios), 1)


def build_pcap(path, frames):
    """Escribe un pcap little-endian valido (especificacion libpcap)."""
    out = bytearray()
    out += struct.pack("<IHHiIII", 0xa1b2c3d4, 2, 4, 0, 0, 262144, 1)
    for ts, frame in frames:
        out += struct.pack("<IIII", int(ts), int((ts % 1) * 1e6),
                           len(frame), len(frame))
        out += frame
    Path(path).write_bytes(bytes(out))


def tcp_frame(src, dst, sport, dport, payload=b"", flags=0x02):
    tcp = struct.pack("!HHIIBBHHH", sport, dport, 1, 1, 5 << 4, flags,
                      8192, 0, 0) + payload
    total = 20 + len(tcp)
    ip = struct.pack("!BBHHHBBH", 0x45, 0, total, 1, 0, 64, 6, 0) + \
        bytes(map(int, src.split("."))) + bytes(map(int, dst.split(".")))
    eth = b"\x00" * 6 + b"\x11" * 6 + struct.pack("!H", 0x0800)
    return eth + ip + tcp


class TestNetShield(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_pcap_roundtrip(self):
        frame = tcp_frame("10.0.0.1", "10.0.0.2", 44444, 80, b"GET /")
        path = self.tmp / "t.pcap"
        build_pcap(path, [(1000000.5, frame)])
        records = list(read_pcap(path))
        self.assertEqual(len(records), 1)
        ts, raw = records[0]
        self.assertAlmostEqual(ts, 1000000.5, places=3)
        pkt = decode_frame(ts, raw)
        self.assertEqual(pkt.src, "10.0.0.1")
        self.assertEqual(pkt.dport, 80)
        self.assertEqual(pkt.payload, b"GET /")

    def test_corrupt_pcap_rejected(self):
        path = self.tmp / "bad.pcap"
        path.write_bytes(b"\x00" * 10)
        with self.assertRaises(PcapError):
            list(read_pcap(path))

    def test_rule_content_match(self):
        rules = [{"type": "netshield", "name": "banner", "proto": "tcp",
                  "dst_port": "80", "content": "Server: NexoraOS",
                  "severity": "info"}]
        engine = NetShieldEngine(rules)
        pkt = decode_frame(0, tcp_frame("1.1.1.1", "2.2.2.2", 40000, 80,
                                        b"Server: NexoraOS/1.0\r\n"))
        hits = engine.process_packet(pkt)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["kind"], "rule_match")

    def test_rule_no_match_other_port(self):
        rules = [{"type": "netshield", "name": "banner", "proto": "tcp",
                  "dst_port": "80", "content": "NexoraOS"}]
        engine = NetShieldEngine(rules)
        pkt = decode_frame(0, tcp_frame("1.1.1.1", "2.2.2.2", 40000, 443,
                                        b"NexoraOS"))
        self.assertEqual(engine.process_packet(pkt), [])

    def test_port_scan_anomaly(self):
        engine = NetShieldEngine([], anomaly=None)
        engine.anomaly = type(engine.anomaly)(syn_ports_threshold=5,
                                              sweep_threshold=30, window=60)
        alerts = []
        for port in range(40000, 40007):
            pkt = Packet(1000.0 + port, "7.7.7.7", "10.0.0.9", "tcp", 5555,
                         port, 0x02, b"")
            alerts.extend(a for a in engine.process_packet(pkt)
                          if a["kind"] == "port_scan")
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["severity"], "high")

    def test_passive_by_design(self):
        engine, _ = None, None  # la inspeccion nunca altera el trafico:
        # el motor solo lee frames y emite eventos; no hay API de inyeccion.
        self.assertTrue(hasattr(NetShieldEngine, "process_pcap"))
        self.assertFalse(hasattr(NetShieldEngine, "send"))


class TestGuardianCore(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bus = EventBus(self.tmp)
        self.enforce = FakeEnforcement()

    def _core(self, **kw):
        kw.setdefault("rules_paths", [str(SECURITY / "rules")])
        return GuardianCore(state_dir=self.tmp, bus=self.bus,
                            enforce=self.enforce, **kw)

    def test_cycle_consumes_bus_once(self):
        core = self._core()
        self.bus.publish(make_event("failguard", "auth_failure", "low",
                                    {"ip": "1.2.3.4"}))
        results = core.cycle()
        self.assertEqual(len(results), 1)
        self.assertEqual(core.metrics["events_seen"], 1)
        self.assertEqual(core.cycle(), [])  # cursor avanzado: sin releer

    def test_dedup_counts_occurrences(self):
        core = self._core()
        for _ in range(5):
            self.bus.publish(make_event("failguard", "auth_failure", "medium",
                                        {"ip": "3.3.3.3"}))
        results = core.cycle()
        self.assertEqual(len(results), 5)
        self.assertGreaterEqual(core.metrics["events_deduped"], 4)
        levels = [r["level"] for r in results]
        self.assertEqual(levels[0], LEVEL_OBSERVE)
        # la restriccion se aplica una vez; repeticiones sobre un sujeto ya
        # restringido pasan a solicitud de confirmacion (antifalsos-positivos)
        self.assertEqual(levels[3], LEVEL_RESTRICT)
        self.assertEqual(levels[-1], LEVEL_CONFIRM)

    def test_restriction_enforced_with_ttl_and_expiry(self):
        core = self._core()
        for _ in range(5):
            self.bus.publish(make_event("failguard", "auth_failure", "high",
                                        {"ip": "4.4.4.4"}))
        core.cycle()
        self.assertIn("4.4.4.4", self.enforce.banned)
        active = core.decisions.active_restrictions()
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["ttl"], 900)
        # caducidad inmediata: reversion nivel 6
        reverted = core.expire(now=active[0]["expires_at"] + 1)
        self.assertEqual(reverted[0]["level"], LEVEL_REVERT)
        self.assertNotIn("4.4.4.4", self.enforce.banned)

    def test_no_restriction_without_local_evidence(self):
        core = self._core()
        for _ in range(5):
            self.bus.publish(make_event("crowd", "intel_hit", "critical",
                                        {"ip": "5.5.5.5"},
                                        meta={"intel_score": 25}))
        results = core.cycle()
        levels = [r["level"] for r in results]
        self.assertNotIn(LEVEL_RESTRICT, levels)
        self.assertEqual(self.enforce.apply_calls, 0)

    def test_pending_confirmation_after_active_restriction(self):
        core = self._core()
        subject = {"ip": "6.6.6.6"}
        for _ in range(5):
            self.bus.publish(make_event("failguard", "auth_failure", "high",
                                        dict(subject)))
        core.cycle()
        for _ in range(5):
            self.bus.publish(make_event("netshield", "port_scan", "high",
                                        dict(subject)))
        results = core.cycle()
        self.assertIn(LEVEL_CONFIRM, [r["level"] for r in results])
        self.assertEqual(self.enforce.apply_calls, 1)

    def test_confirm_flow(self):
        core = self._core()
        key = json.dumps({"ip": "7.7.7.7"}, sort_keys=True)
        core.confirm(key, True)
        entries = [d for d in core.decisions.read()
                   if d["subject"].get("ip") == "7.7.7.7"]
        self.assertTrue(entries and entries[-1]["level"] == LEVEL_RESTRICT)
        core.confirm(key, False)
        entries = core.decisions.read()
        self.assertIn("confirmacion denegada", entries[-1]["reason"])

    def test_correlation_between_engines(self):
        core = self._core()
        subject = {"ip": "8.8.8.8"}
        self.bus.publish(make_event("netshield", "port_scan", "medium",
                                    dict(subject)))
        core.cycle()
        self.bus.publish(make_event("failguard", "auth_failure", "medium",
                                    dict(subject)))
        results = core.cycle()
        self.assertTrue(any(r["correlated"] for r in results))
        self.assertIn(LEVEL_CORRELATE, [r["level"] for r in results])

    def test_modes_never_disable_essential_protection(self):
        core = self._core()
        for mode in ("game", "office", "forge", "hacking", "stealth"):
            core.set_mode(mode)
            profile = core.effective_profile()
            self.assertTrue(profile["failguard"])
            self.assertTrue(profile["bus_evaluation"])
        with self.assertRaises(ValueError):
            core.set_mode("inexistente")

    def test_status_and_metrics_are_measured(self):
        core = self._core()
        status = core.status()
        self.assertTrue(status["hardware"]["ram_total_mb"] >= 0)
        self.assertIn("rss_mb", status["process"])
        self.assertIn("metrics", status)

    def test_system_class_from_real_meminfo(self):
        klass = system_class()
        self.assertIn(klass["profile"], ("light", "balanced", "extended"))
        self.assertIn(klass["class"], ("modesto", "intermedio", "potente",
                                       "desconocido"))


class TestRulesAndImporters(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_validate_own_format(self):
        with self.assertRaises(rules_mod.RuleError):
            rules_mod.validate_rule({"type": "rara", "name": "x"})
        with self.assertRaises(rules_mod.RuleError):
            rules_mod.validate_rule({"type": "failguard", "name": "x",
                                     "pattern": "[", "threshold": 1,
                                     "window": 1, "ban_seconds": 1})

    def test_load_builtin_rules(self):
        rules = rules_mod.load_rules([str(SECURITY / "rules")])
        self.assertGreaterEqual(len(rules), 4)

    def test_import_fail2ban_partial(self):
        text = """
# comentario
failregex = ^%(__prefix_line)sFailed <HOST> test$
            ^authentication failure.* rhost=<HOST>$
journalmatch = _SYSTEMD_UNIT=sshd.service
"""
        rules, warnings = rules_mod.import_fail2ban_filter(text, "f2b-test")
        self.assertEqual(len(rules), 1)
        self.assertIn("journalmatch", " ".join(warnings))
        self.assertEqual(rules[0]["imported_from"], "fail2ban (parcial)")

    def test_import_fail2ban_without_host_fails(self):
        with self.assertRaises(rules_mod.RuleError):
            rules_mod.import_fail2ban_filter("failregex = nada que ver\n", "x")

    def test_import_suricata_partial(self):
        text = """
# ET-open ejemplo
alert tcp $EXTERNAL_NET any -> $HOME_NET 22 (msg:"ssh brute"; content:"SSH-2.0-Go"; sid:1000001; rev:1; severity:2;)
alert tcp any any <> any any (msg:"bidir"; sid:1000002; rev:1;)
drop tcp any any -> any 80 (msg:"drop omitido"; sid:1000003; rev:1;)
alert http any any -> any any (msg:"pcre"; pcre:"/x/"; sid:1000004; rev:1;)
"""
        rules, warnings = rules_mod.import_suricata_rules(text)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["name"], "suricata-1000001")
        self.assertEqual(rules[0]["content"], "SSH-2.0-Go")
        self.assertEqual(rules[0]["severity"], "high")
        self.assertGreaterEqual(len(warnings), 3)

    def test_import_suricata_hex_content(self):
        text = ('alert tcp any any -> any 4444 (msg:"hex"; '
                'content:"|41 42|"; sid:10; rev:1; severity:3;)')
        rules, _ = rules_mod.import_suricata_rules(text)
        self.assertEqual(rules[0]["content"], "AB")

    def test_import_crowdsec_partial(self):
        text = """
type: trigger
name: crowdsecurity/ssh-bf
filter: evt.Meta.service == 'ssh' && evt.Meta.log_type == 'auth_failed'
"""
        rule, warnings = rules_mod.import_crowdsec_scenario(text, "ssh-bf")
        self.assertEqual(rule["imported_from"], "crowdsec (parcial)")
        self.assertTrue(rule["conditions"])

    def test_imported_suricata_rule_works_in_engine(self):
        text = ('alert tcp any any -> any 9999 (msg:"ecb ping"; '
                'content:"NEXORA-PROBE"; sid:99; rev:1; severity:2;)')
        rules, _ = rules_mod.import_suricata_rules(text)
        engine = NetShieldEngine(rules)
        pkt = decode_frame(0, tcp_frame("1.1.1.1", "2.2.2.2", 50000, 9999,
                                        b"NEXORA-PROBE"))
        hits = engine.process_packet(pkt)
        self.assertEqual(len(hits), 1)


class TestSentinelIntegration(unittest.TestCase):
    """Integracion real: Sentinel publica en el bus y Guardian Core consume."""

    def _load_sentinel(self):
        import importlib.util
        from importlib.machinery import SourceFileLoader
        path = REPO / "system" / "sentinel" / "nexora-sentinel"
        loader = SourceFileLoader("nexora_sentinel_test", str(path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        return module

    def test_sentinel_publishes_and_core_consumes(self):
        import os
        tmp = Path(tempfile.mkdtemp())
        os.environ["NEXORA_GUARDIAN_STATE_DIR"] = str(tmp)
        try:
            sentinel = self._load_sentinel()
            self.assertTrue(sentinel.publish_bus_event(
                "process_suspect", "high", {"pid": 123, "comm": "xmrig"},
                "Proceso sospechoso", {"score": 80}))
            core = GuardianCore(state_dir=tmp, bus=EventBus(tmp),
                                enforce=FakeEnforcement(),
                                rules_paths=[str(SECURITY / "rules")])
            results = core.cycle()
            self.assertEqual(len(results), 1)
        finally:
            os.environ.pop("NEXORA_GUARDIAN_STATE_DIR", None)

    def test_sentinel_publish_without_state_dir_is_safe(self):
        import os
        sentinel = self._load_sentinel()
        os.environ["NEXORA_GUARDIAN_STATE_DIR"] = "/proc/inexistente/bloqueado"
        try:
            self.assertFalse(sentinel.publish_bus_event(
                "process_suspect", "high", {"pid": 1}, "x"))
        finally:
            os.environ.pop("NEXORA_GUARDIAN_STATE_DIR", None)


class TestCLI(unittest.TestCase):
    """Pruebas de humo de los cuatro CLI con estado aislado."""

    def _run(self, script, *args, timeout=60):
        import os
        import subprocess
        env = dict(os.environ)
        env["NEXORA_GUARDIAN_STATE_DIR"] = tempfile.mkdtemp()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        r = subprocess.run([sys.executable, str(script), *args],
                           capture_output=True, text=True, env=env,
                           timeout=timeout)
        return r

    def test_core_status(self):
        r = self._run(SECURITY / "core" / "nexora-guardian-core", "status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Nexora Guardian", r.stdout)

    def test_core_cycle_and_expire(self):
        r = self._run(SECURITY / "core" / "nexora-guardian-core", "cycle")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self._run(SECURITY / "core" / "nexora-guardian-core", "expire")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_core_mode_invalid(self):
        r = self._run(SECURITY / "core" / "nexora-guardian-core", "mode",
                      "cualquiera")
        self.assertEqual(r.returncode, 2)

    def test_core_rules_list(self):
        r = self._run(SECURITY / "core" / "nexora-guardian-core", "rules",
                      "list")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sshd-auth-failures", r.stdout)

    def test_failguard_status_and_trust(self):
        r = self._run(SECURITY / "failguard" / "nexora-failguard", "status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sshd-auth-failures", r.stdout)
        tmpfile = Path(tempfile.mkdtemp()) / "trust.json"
        r = self._run(SECURITY / "failguard" / "nexora-failguard", "trust",
                      "add", "10.20.0.0/16")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_failguard_test_filter(self):
        log = Path(tempfile.mkdtemp()) / "auth.log"
        log.write_text("\n".join(
            ["Failed password for invalid user admin from 203.0.113.9 port 22 ssh2"]
            * 6) + "\n", encoding="utf-8")
        tmpdir = tempfile.mkdtemp()
        filter_file = Path(tmpdir) / "filtro.nrule"
        filter_file.write_text(json.dumps({
            "type": "failguard", "name": "test-filter",
            "pattern": "Failed password for (?:invalid user )?(?P<user>\\S+) from (?P<ip>[0-9a-fA-F.:]+)",
            "threshold": 5, "window": 600, "ban_seconds": 60}), encoding="utf-8")
        r = self._run(SECURITY / "failguard" / "nexora-failguard", "test",
                      str(filter_file), str(log))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("eventos: 6", r.stderr)

    def test_crowd_status_consent_reputation(self):
        base = SECURITY / "crowd" / "nexora-crowd"
        r = self._run(base, "status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("scenarios", r.stdout)
        r = self._run(base, "consent", "on")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self._run(base, "share", "export", "/tmp/nope.json")
        self.assertEqual(r.returncode, 1)  # sin cache de indicadores: vacio OK
        r = self._run(base, "reputation", "8.8.8.8")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_netshield_status_rules(self):
        base = SECURITY / "netshield" / "nexora-netshield"
        r = self._run(base, "status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("inspeccion pasiva", r.stdout)
        r = self._run(base, "rules")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("example-http-banner", r.stdout)

    def test_netshield_analyze(self):
        pcap = Path(tempfile.mkdtemp()) / "t.pcap"
        build_pcap(pcap, [(1000.0, tcp_frame("1.1.1.1", "2.2.2.2", 40000, 80,
                                             b"Server: NexoraOS"))])
        r = self._run(SECURITY / "netshield" / "nexora-netshield", "analyze",
                      str(pcap))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"packets": 1', r.stdout)


if __name__ == "__main__":
    unittest.main()
