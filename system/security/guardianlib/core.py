"""Guardian Core: coordinador central de la suite Nexora Guardian.

Unico evaluador del bus de eventos (los cuatro motores solo publican):
- deduplicacion por identidad y conteo de repeticiones,
- puntuacion de riesgo (risk.py),
- correlacion entre motores (reglas .nrule tipo "correlation"),
- niveles de respuesta coordinados (decisions.py),
- perfiles de recursos segun hardware real (memoria, CPUs, carga),
- metricas medidas (CPU/RSS del proceso, eventos/s), nunca inventadas,
- API local por socket Unix y panel de estado.
"""
import json
import os
import socket
import time
from pathlib import Path

from . import rules as rules_mod
from .decisions import (DecisionLog, Enforcement, LEVEL_CONFIRM, LEVEL_NAMES,
                        LEVEL_OBSERVE, LEVEL_RESTRICT, LEVEL_REVERT,
                        evaluate_level)
from .events import EventBus, dedup_key, state_root, subject_key
from .risk import score_event

ENGINE_ORDER = ("sentinel", "crowd", "failguard", "netshield")

MODE_PROFILES = {
    # modo -> (intervalo, correlacion, netshield)
    "game":     (30, False, False),   # bajo consumo: failguard y core ligeros
    "office":   (15, True, True),
    "forge":    (15, True, True),
    "hacking":  (10, True, True),     # laboratorio: inspeccion completa
    "stealth":  (10, True, True),
}

PROFILE_INTERVAL = {"light": 30, "balanced": 15, "extended": 10}
PROFILE_WINDOW = {"light": 120, "balanced": 300, "extended": 600}
PROFILE_MAX_EVENTS = {"light": 500, "balanced": 2000, "extended": 10000}


def read_meminfo():
    info = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            key, _, rest = line.partition(":")
            info[key.strip()] = int(rest.strip().split()[0])  # kB
    except (OSError, ValueError, IndexError):
        return {}
    return info


def system_class():
    """Clasificacion honesta del hardware (solo valores medidos)."""
    meminfo = read_meminfo()
    total_mb = meminfo.get("MemTotal", 0) // 1024
    cpus = os.cpu_count() or 1
    if total_mb and total_mb < 4096:
        klass, profile = "modesto", "light"
    elif total_mb and total_mb < 16384:
        klass, profile = "intermedio", "balanced"
    elif total_mb:
        klass, profile = "potente", "extended"
    else:
        klass, profile = "desconocido", "balanced"
    return {"ram_total_mb": total_mb, "cpus": cpus, "class": klass,
            "profile": profile}


def process_usage(pid=None):
    """Uso real del propio proceso (sin datos simulados)."""
    pid = pid or os.getpid()
    try:
        status = Path("/proc/%d/status" % pid).read_text(encoding="utf-8")
        rss_kb = next(int(l.split()[1]) for l in status.splitlines()
                      if l.startswith("VmRSS:"))
    except (OSError, StopIteration, ValueError):
        rss_kb = None
    try:
        stat = Path("/proc/%d/stat" % pid).read_text(encoding="utf-8").split()
        cpu_ticks = int(stat[13]) + int(stat[14])
    except (OSError, IndexError, ValueError):
        cpu_ticks = None
    return {"rss_mb": round(rss_kb / 1024, 1) if rss_kb else None,
            "cpu_ticks": cpu_ticks}


class CorrelationEngine:
    """Correlacion de eventos entre motores dentro de una ventana."""

    def __init__(self, rules, window=300):
        self.rules = [r for r in rules if r.get("type") == "correlation"]
        self.window = window
        self.recent = []  # [(ts, kind, subject_key)]

    def observe(self, event, ts=None):
        ts = time.time() if ts is None else ts
        self.recent.append((ts, event.get("kind"), subject_key(event)))
        self.recent = [r for r in self.recent if ts - r[0] <= self.window]

    def evaluate(self, event, ts=None):
        """Devuelve (correlado, nombres). Un evento correla si con los eventos
        previos del mismo sujeto (misma IP/usuario) se cubren las >= 2
        condiciones de una regla, aunque vengan de motores distintos."""
        ts = time.time() if ts is None else ts
        matched = []
        subject = subject_key(event)
        for rule in self.rules:
            kinds_needed = {c["kind"] for c in rule["conditions"]}
            if event.get("kind") not in kinds_needed:
                continue
            present = {event["kind"]}
            for rts, kind, key in self.recent:
                if ts - rts <= rule.get("window", self.window) and key == subject:
                    present.add(kind)
            if kinds_needed <= present:
                matched.append(rule["name"])
        return (bool(matched), matched)


class GuardianCore:
    def __init__(self, state_dir=None, rules_paths=None, mode="office",
                 bus=None, enforce=None, clocks=None):
        self.root = Path(state_dir) if state_dir else state_root()
        self.root.mkdir(parents=True, exist_ok=True)
        self.bus = bus if bus is not None else EventBus(self.root)
        self.enforce = enforce if enforce is not None else Enforcement()
        self.decisions = DecisionLog(self.root)
        rules = []
        self.warnings = []
        for path in (rules_paths or []):
            try:
                rules.extend(rules_mod.load_rules([path]))
            except (rules_mod.RuleError, ValueError, OSError) as exc:
                self.warnings.append("reglas %s: %s" % (path, exc))
        self.rules = rules
        self.mode = mode
        self.set_mode(mode)
        klass = system_class()
        self.profile = klass["profile"]
        self.cursor_path = self.root / "bus.cursor"
        self.cursor = self._load_cursor()
        self.occurrences = {}   # dedup_key -> [ts]
        self.correlation = CorrelationEngine(rules, PROFILE_WINDOW[self.profile])
        self.pending_confirm = {}  # subject_key -> ts
        self.metrics = {"events_seen": 0, "events_deduped": 0,
                        "restrictions": 0, "reverted": 0}

    # ---------------- modo y perfiles ----------------
    def set_mode(self, mode):
        if mode not in MODE_PROFILES:
            raise ValueError("modo invalido: %r (validos: %s)"
                             % (mode, ", ".join(MODE_PROFILES)))
        self.mode = mode
        interval, correlate, netshield = MODE_PROFILES[mode]
        self.interval = interval
        self.correlate_enabled = correlate
        self.netshield_enabled = netshield
        (self.root / "mode.json").write_text(
            json.dumps({"mode": mode, "interval": interval,
                        "correlate": correlate, "netshield": netshield},
                       sort_keys=True), encoding="utf-8")

    def effective_profile(self):
        """El modo nunca desactiva protecciones esenciales: failguard y la
        evaluacion del bus siguen activos en todos los modos."""
        return {"mode": self.mode, "hardware_profile": self.profile,
                "interval": self.interval,
                "correlation": self.correlate_enabled,
                "netshield": self.netshield_enabled,
                "failguard": True, "bus_evaluation": True}

    # ---------------- bus ----------------
    def _load_cursor(self):
        try:
            return int(self.cursor_path.read_text().strip())
        except (OSError, ValueError):
            return 0

    def _save_cursor(self, value):
        self.cursor_path.write_text(str(value))

    def cycle(self, now=None):
        """Un ciclo de coordinacion: leer bus una sola vez, evaluar, decidir."""
        now = time.time() if now is None else now
        events, size = self.bus.read(after_byte=self.cursor)
        self.cursor = size
        self._save_cursor(size)
        self.bus.rotate()
        results = []
        for event in events[:PROFILE_MAX_EVENTS[self.profile]]:
            outcome = self.evaluate_event(event, now=now)
            if outcome:
                results.append(outcome)
        return results

    def evaluate_event(self, event, now=None):
        now = time.time() if now is None else now
        key = dedup_key(event)
        window = PROFILE_WINDOW[self.profile]
        occurrences = [t for t in self.occurrences.get(key, []) if now - t <= window]
        occurrences.append(event.get("ts", now))
        self.occurrences[key] = occurrences
        if len(occurrences) > 1:
            self.metrics["events_deduped"] += 1
        self.metrics["events_seen"] += 1

        correlated = False
        names = []
        if self.correlate_enabled:
            correlated, names = self.correlation.evaluate(event, now)
            self.correlation.observe(event, now)

        intel = int(event.get("meta", {}).get("intel_score", 0))
        score = score_event(event, occurrences=len(occurrences),
                            correlated=correlated, intel_score=intel)
        local_evidence = event.get("source") != "crowd" or "intel_score" not in event.get("meta", {})
        level = evaluate_level(
            score, local_evidence=local_evidence,
            occurrences=len(occurrences), correlated=correlated,
            pending_confirmation=key in self.pending_confirm)

        subject_key = json.dumps(event.get("subject", {}), sort_keys=True)
        if level == LEVEL_RESTRICT:
            if self._has_active_restriction(event.get("subject", {}), now):
                level = LEVEL_CONFIRM
                self.pending_confirm[key] = now
            else:
                self.apply_restriction(event, score)
        elif level == LEVEL_CONFIRM:
            self.pending_confirm[key] = now
        self.decisions.record(
            LEVEL_NAMES.get(level, level) and level, event.get("subject", {}),
            reason=event.get("summary") or event.get("kind"),
            engine="core", event_id=event.get("id"),
            meta={"score": score, "occurrences": len(occurrences),
                  "correlated": names, "source": event.get("source"),
                  "dedup_key": key, "subject_key": subject_key,
                  "evaluated_level": level})
        return {"event_id": event.get("id"), "level": level, "score": score,
                "correlated": names, "occurrences": len(occurrences)}

    def _has_active_restriction(self, subject, now):
        for entry in self.decisions.active_restrictions(now=now):
            if entry.get("subject") == subject:
                return True
        return False

    def apply_restriction(self, event, score):
        subject = event.get("subject", {})
        ip = subject.get("ip")
        ttl = int(event.get("meta", {}).get("ban_seconds", 900))
        enforced, detail = (self.enforce.apply(ip, ttl) if ip
                            else (False, "sujeto sin IP"))
        self.metrics["restrictions"] += 1
        return self.decisions.record(
            LEVEL_RESTRICT, subject, reason="restriccion temporal (score %d)" % score,
            engine="core", ttl=ttl, enforced=enforced, enforce_detail=detail,
            event_id=event.get("id"))

    def confirm(self, subject_key, approve, now=None):
        """Respuesta humana a una solicitud de confirmacion (nivel 4)."""
        self.pending_confirm.pop(subject_key, None)
        subject = json.loads(subject_key)
        if approve:
            entry = self.decisions.record(
                LEVEL_RESTRICT, subject, reason="restriccion aprobada por operador",
                engine="core", ttl=900,
                enforced=False, enforce_detail="aplicacion diferida al ciclo")
            ip = subject.get("ip")
            if ip:
                enforced, detail = self.enforce.apply(ip, 900)
                entry["enforced"] = enforced
                entry["enforce_detail"] = detail
            return entry
        return self.decisions.record(LEVEL_OBSERVE, subject,
                                     reason="confirmacion denegada por operador",
                                     engine="core")

    def expire(self, now=None):
        """Caducidad y reversion automatica (nivel 6)."""
        now = time.time() if now is None else now
        reverted = []
        for entry in self.decisions.expired_restrictions(now=now):
            ip = entry.get("subject", {}).get("ip")
            detail = "caducada"
            if ip:
                _ok, detail = self.enforce.revert(ip)
            self.metrics["reverted"] += 1
            reverted.append(self.decisions.record(
                LEVEL_REVERT, entry["subject"],
                reason="reversion automatica por caducidad (%s)" % detail,
                engine="core", ts=now))
        return reverted

    # ---------------- estado, metricas, API ----------------
    def status(self):
        klass = system_class()
        usage = process_usage()
        active = self.decisions.active_restrictions()
        return {
            "suite": "Nexora Guardian",
            "version": "0.1.0",
            "mode": self.mode,
            "profile": self.effective_profile(),
            "hardware": klass,
            "rules_loaded": len(self.rules),
            "engine_units": {name: True for name in ENGINE_ORDER},
            "active_restrictions": len(active),
            "metrics": dict(self.metrics),
            "process": usage,
            "warnings": self.warnings,
            "decisions_log": str(self.decisions.path),
        }

    def api_serve(self, path=None, timeout=0.5):
        """API local por socket Unix (loopback del sistema de ficheros)."""
        path = Path(path) if path else self.root / "guardian.sock"
        if path.exists():
            path.unlink()
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(path))
        srv.listen(4)
        srv.settimeout(timeout)
        try:
            while True:
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    continue
                with conn:
                    conn.settimeout(5)
                    data = b""
                    while b"\n" not in data and len(data) < 65536:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    try:
                        request = json.loads(data.decode("utf-8") or "{}")
                    except ValueError:
                        request = {}
                    response = self.api_handle(request)
                    conn.sendall(json.dumps(response, ensure_ascii=False).encode("utf-8"))
        finally:
            srv.close()
            if path.exists():
                path.unlink()

    def api_handle(self, request):
        cmd = request.get("cmd", "status")
        if cmd == "status":
            return self.status()
        if cmd == "decisions":
            return {"decisions": self.decisions.read()[-200:]}
        if cmd == "restrictions":
            return {"active": self.decisions.active_restrictions()}
        if cmd == "cycle":
            return {"results": self.cycle()}
        if cmd == "expire":
            return {"reverted": self.expire()}
        if cmd == "confirm":
            return self.confirm(request.get("subject_key", "{}"),
                                bool(request.get("approve")))
        return {"error": "comando desconocido: %s" % cmd}
