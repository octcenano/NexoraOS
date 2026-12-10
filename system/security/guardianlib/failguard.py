"""Nexora Failguard: proteccion frente a intentos repetidos de autenticacion.

Arquitectura propia (inspirada en el concepto de fail2ban, sin su codigo):
lectura incremental de logs con offsets persistentes, filtros .nrule con
regex, contadores en ventanas temporales, restricciones temporales con
caducidad automatica, listas de confianza y registro/reversion de decisiones.
"""
import ipaddress
import re
import time
from pathlib import Path

from .decisions import DecisionLog, Enforcement, LEVEL_RESTRICT, LEVEL_REVERT
from .events import make_event


class LogTail:
    """Lectura incremental de un fichero de log con offset persistente.

    Detecta rotaciones y truncados (offset mayor que el tamano actual) y
    reinicia la lectura. `journal:<unidad>` delega en journalctl (solo si
    esta disponible); en las pruebas se usan ficheros temporales.
    """

    def __init__(self, path, offsets_path):
        self.source = str(path)
        self.offsets_path = Path(offsets_path)
        self._offset = self._load_offset()

    def _load_offset(self):
        try:
            data = self.offsets_path.read_text(encoding="utf-8")
            return int(data.strip() or "0")
        except (OSError, ValueError):
            return 0

    def _save_offset(self, value):
        self.offsets_path.parent.mkdir(parents=True, exist_ok=True)
        self.offsets_path.write_text(str(value), encoding="utf-8")

    def read_new_lines(self):
        if self.source.startswith("journal:"):
            return self._read_journal()
        path = Path(self.source)
        if not path.exists():
            return []
        size = path.stat().st_size
        if self._offset > size:
            self._offset = 0  # truncado o rotacion detectada
        with open(path, "rb") as fh:
            fh.seek(self._offset)
            data = fh.read()
        self._offset = size
        self._save_offset(self._offset)
        lines = []
        for raw in data.splitlines():
            try:
                lines.append(raw.decode("utf-8", "replace"))
            except Exception:
                continue
        return lines

    def _read_journal(self):
        unit = self.source.split(":", 1)[1]
        import shutil
        import subprocess
        if not shutil.which("journalctl"):
            return []
        since = "-" if self._offset == 0 else "-%ds" % int(time.time() - self._offset)
        if self._offset:
            since = "@" + str(int(self._offset))
        r = subprocess.run(["journalctl", "-u", unit, "--since", since,
                            "--no-pager", "-q", "-o", "cat"],
                           capture_output=True, text=True)
        self._offset = int(time.time())
        self._save_offset(self._offset)
        return [l for l in r.stdout.splitlines() if l.strip()]


class TrustList:
    """Exclusiones: IPs, redes CIDR y nombres de usuario de confianza."""

    def __init__(self, entries=None):
        self.networks = []
        self.users = set()
        for entry in entries or []:
            entry = str(entry).strip()
            if not entry:
                continue
            try:
                self.networks.append(ipaddress.ip_network(entry, strict=False))
            except ValueError:
                self.users.add(entry)

    def allows(self, subject):
        ip = subject.get("ip")
        if ip:
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                addr = None
            if addr and any(addr in net for net in self.networks):
                return True
        user = subject.get("user")
        return bool(user and user in self.users)


class Window:
    """Contador por sujeto dentro de una ventana temporal deslizante."""

    def __init__(self, window_seconds):
        self.window = window_seconds
        self.hits = {}

    def add(self, subject, ts=None):
        ts = time.time() if ts is None else ts
        key = self._key(subject)
        bucket = [t for t in self.hits.get(key, []) if ts - t <= self.window]
        bucket.append(ts)
        self.hits[key] = bucket
        return len(bucket)

    def count(self, subject, ts=None):
        ts = time.time() if ts is None else ts
        key = self._key(subject)
        bucket = [t for t in self.hits.get(key, []) if ts - t <= self.window]
        self.hits[key] = bucket
        return len(bucket)

    def prune(self, ts=None):
        ts = time.time() if ts is None else ts
        for key in list(self.hits):
            self.hits[key] = [t for t in self.hits[key] if ts - t <= self.window]
            if not self.hits[key]:
                del self.hits[key]

    @staticmethod
    def _key(subject):
        return str(subject.get("ip") or subject.get("user") or "-")


class FailguardEngine:
    def __init__(self, rules, state_dir, trust_entries=None, on_event=None,
                 enforce=None):
        self.rules = list(rules)
        self.state_dir = Path(state_dir)
        self.trust = TrustList(trust_entries)
        self.on_event = on_event
        self.enforce = enforce if enforce is not None else Enforcement()
        self.decisions = DecisionLog(self.state_dir)
        self.windows = {}
        self.tails = {}
        for rule in self.rules:
            self.windows[rule["name"]] = Window(rule["window"])
            path = rule.get("path") or rule.get("journal_unit")
            if path:
                key = (rule["name"], str(path))
                self.tails[key] = LogTail(str(path).replace("journal:", "journal:"),
                                          self.state_dir / ("offset-%s-%s"
                                                            % (rule["name"],
                                                               re.sub(r"\W+", "_", str(path)))[:80]))

    def process_line(self, rule, line, ts=None):
        m = re.search(rule["pattern"], line)
        if not m:
            return None
        groups = m.groupdict()
        subject = {}
        if groups.get("ip"):
            subject["ip"] = groups["ip"]
        if groups.get("user"):
            subject["user"] = groups["user"]
        if not subject:
            subject["user"] = "desconocido"
        if self.trust.allows(subject):
            return None  # exclusion explicita: en lista de confianza
        count = self.windows[rule["name"]].add(subject, ts)
        event = make_event("failguard", "auth_failure", "medium", subject,
                           summary="%s: %d/%s fallos" % (rule["name"], count,
                                                         rule["threshold"]),
                           raw=line, meta={"filter": rule["name"], "count": count},
                           ts=ts)
        if self.on_event:
            self.on_event(event)
        if count >= rule["threshold"]:
            self.restrict(subject, rule, count, ts=ts)
        return event

    def poll(self, ts=None):
        """Ciclo: lee cada log incrementalmente y evalua filtros."""
        events = []
        for (name, _path), tail in self.tails.items():
            rule = next(r for r in self.rules if r["name"] == name)
            for line in tail.read_new_lines():
                ev = self.process_line(rule, line, ts=ts)
                if ev:
                    events.append(ev)
        for window in self.windows.values():
            window.prune(ts)
        return events

    def restrict(self, subject, rule, count, ts=None):
        ttl = int(rule.get("ban_seconds", 900))
        # antifalsos-positivos: no re-bloquear un sujeto ya restringido
        for active in self.decisions.active_restrictions(now=ts):
            if active.get("subject") == subject:
                return None
        ip = subject.get("ip")
        enforced = False
        detail = "sujeto sin IP: registrado para revision"
        if ip:
            enforced, detail = self.enforce.apply(ip, ttl)
        entry = self.decisions.record(
            LEVEL_RESTRICT, subject,
            reason="%s: %d fallos en %ds" % (rule["name"], count, rule["window"]),
            engine="failguard", ttl=ttl, enforced=enforced, enforce_detail=detail,
            meta={"filter": rule["name"]}, ts=ts)
        return entry

    def expire(self, now=None):
        """Caducidad y reversion (nivel 6) de restricciones vencidas."""
        now = time.time() if now is None else now
        reverted = []
        for entry in self.decisions.expired_restrictions(now=now):
            ip = entry.get("subject", {}).get("ip")
            detail = "caducada"
            if ip:
                ok, detail = self.enforce.revert(ip)
            entry_out = self.decisions.record(
                LEVEL_REVERT, entry["subject"],
                reason="caducidad de restriccion (%s)" % detail,
                engine="failguard", ts=now,
                meta={"original_ts": entry["ts"]})
            reverted.append(entry_out)
        return reverted
