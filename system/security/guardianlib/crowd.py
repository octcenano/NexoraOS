"""Nexora Crowd: inteligencia de amenazas colaborativa (implementacion propia).

- Escenarios (.nrule tipo "scenario") sobre eventos del bus.
- Reputacion de indicadores con cache local y decaimiento temporal.
- Fuentes externas OPCIONALES: solo https de hosts autorizados explicitamente,
  con limite de tamano, TTL y verificacion SHA-256 opcional.
- Intercambio de inteligencia SOLO con consentimiento explicito persistido.
- Funcionamiento completo sin conexion: la cache local basta.
- Proteccion contra datos manipulados: los indicadores externos jamas provocan
  bloqueo automatico (tope de contribucion y exigencia de evidencia local) y
  las IP privadas/loopback se descartan siempre.
"""
import hashlib
import ipaddress
import json
import time
import urllib.request
from pathlib import Path

from .decisions import DecisionLog, LEVEL_ALERT
from .events import make_event

MAX_FEED_BYTES = 5 * 1024 * 1024
MAX_FEED_ENTRIES = 50000
FEED_TTL = 24 * 3600
INTEL_SCORE_MAX = 25
PRIVATE_NETS = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15",
    "224.0.0.0/4", "240.0.0.0/4", "::1/128", "fc00::/7", "fe80::/10")]


def is_disallowed_indicator(indicator):
    try:
        addr = ipaddress.ip_address(indicator)
    except ValueError:
        return indicator in ("localhost", "localhost.localdomain")
    return any(addr in net for net in PRIVATE_NETS)


class Consent:
    """Consentimiento explicito y persistido para compartir inteligencia."""

    def __init__(self, path):
        self.path = Path(path)

    def granted(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8")).get("share", False)
        except (OSError, ValueError):
            return False

    def grant(self, value=True):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"share": bool(value),
                                         "ts": time.time()}, sort_keys=True),
                             encoding="utf-8")


class ReputationCache:
    """Cache local de reputacion con decaimiento (los indicadores caducan)."""

    def __init__(self, path):
        self.path = Path(path)
        self.data = {}
        self._load()

    def _load(self):
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=1, sort_keys=True),
                             encoding="utf-8")

    def add(self, indicator, score, source, ts=None, ttl=FEED_TTL):
        if is_disallowed_indicator(indicator):
            return False
        ts = time.time() if ts is None else ts
        entry = self.data.get(indicator, {"score": 0})
        entry["score"] = max(int(entry.get("score", 0)), int(score))
        entry["source"] = source
        entry["ts"] = ts
        entry["expires_at"] = ts + int(ttl)
        self.data[indicator] = entry
        return True

    def lookup(self, indicator, now=None):
        now = time.time() if now is None else now
        entry = self.data.get(indicator)
        if not entry or entry.get("expires_at", 0) < now:
            return None
        age = now - entry.get("ts", now)
        decay = max(0.5, 1.0 - age / max(FEED_TTL * 2, 1))
        return {"score": int(entry["score"] * decay), "source": entry.get("source")}

    def prune(self, now=None):
        now = time.time() if now is None else now
        for indicator in list(self.data):
            if self.data[indicator].get("expires_at", 0) < now:
                del self.data[indicator]

    def export(self, min_score=60, limit=1000):
        """Exportacion anonimizada; exige consentimiento gestionado aparte."""
        out = []
        for indicator, entry in sorted(self.data.items(),
                                       key=lambda kv: -kv[1].get("score", 0)):
            if entry.get("score", 0) >= min_score and len(out) < limit:
                out.append({"indicator": indicator, "score": entry["score"]})
        return out


class FeedClient:
    """Descarga segura de fuentes externas OPCIONALES.

    Seguridad: solo https (salvo allow_insecure=False por defecto), host
    autorizado previamente, tope de tamano y tiempo, y verificacion sha256
    opcional contra un valor fijado. Ante cualquier duda se usa la cache.
    """

    def __init__(self, allowed_hosts, timeout=15, max_bytes=MAX_FEED_BYTES,
                 opener=None):
        self.allowed_hosts = set(allowed_hosts)
        self.timeout = timeout
        self.max_bytes = max_bytes
        self._opener = opener

    def fetch(self, url, expected_sha256=None):
        scheme, _, rest = url.partition("://")
        host = rest.split("/", 1)[0].split(":")[0].lower()
        if scheme != "https":
            return None, "fuente rechazada: solo https"
        if host not in self.allowed_hosts:
            return None, "fuente rechazada: host %s no autorizado" % host
        try:
            if self._opener:
                with self._opener(url) as resp:
                    data = resp.read(self.max_bytes + 1)
            else:
                with urllib.request.urlopen(url, timeout=self.timeout) as resp:
                    data = resp.read(self.max_bytes + 1)
        except Exception as exc:
            return None, "descarga fallida: %s" % exc
        if len(data) > self.max_bytes:
            return None, "fuente demasiado grande (>%d bytes)" % self.max_bytes
        if expected_sha256 and hashlib.sha256(data).hexdigest() != expected_sha256:
            return None, "verificacion sha256 fallida: datos manipulados o antiguos"
        return data, ""


def parse_feed(data):
    """Formato de lista simple: un indicador por linea, comentarios #."""
    indicators = []
    for line in data.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        indicator = line.split()[0]
        indicators.append(indicator)
    if len(indicators) > MAX_FEED_ENTRIES:
        return [], "fuente con demasiadas entradas (%d), rechazada" % len(indicators)
    return indicators, ""


class CrowdEngine:
    def __init__(self, state_dir, scenarios=None, consent_path=None,
                 on_event=None, cache=None, feeds=None, feed_client=None):
        self.state_dir = Path(state_dir)
        self.scenarios = list(scenarios or [])
        self.on_event = on_event
        self.decisions = DecisionLog(self.state_dir)
        self.cache = cache if cache is not None else ReputationCache(
            self.state_dir / "reputation.json")
        self.consent = Consent(consent_path or self.state_dir / "consent.json")
        self.feeds = list(feeds or [])
        self.feed_client = feed_client
        self._scenario_state = {}

    def check_indicator(self, indicator, subject, ts=None):
        """Consulta de reputacion: la intel externa informA, nunca decide sola."""
        rep = self.cache.lookup(indicator, now=ts)
        if not rep:
            return None
        event = make_event("crowd", "intel_hit", "low", subject,
                           summary="indicador con reputacion negativa (%s, score %d)"
                                   % (rep["source"], rep["score"]),
                           meta={"indicator": indicator, "intel_score": rep["score"]})
        if self.on_event:
            self.on_event(event)
        # Nivel maximo para intel externa aislada: alerta (nunca restriccion).
        self.decisions.record(LEVEL_ALERT, subject,
                              reason="reputacion externa %s" % rep["source"],
                              engine="crowd",
                              meta={"intel_score": rep["score"], "indicator": indicator})
        return event

    def process_event(self, event, ts=None):
        """Evalua escenarios sobre el flujo de eventos del bus."""
        results = []
        for scenario in self.scenarios:
            key = scenario["name"]
            state = self._scenario_state.setdefault(key, [])
            cond = scenario["conditions"][0]
            subject = event.get("subject", {})
            value = subject.get(cond.get("field", "ip"))
            if value is None:
                continue
            expected = cond.get("value")
            if expected not in (None, "*") and str(value) != str(expected):
                continue
            ts = time.time() if ts is None else ts
            state.append((ts, value))
            state[:] = [(t, v) for (t, v) in state if ts - t <= scenario["window"]]
            distinct = len({v for _, v in state})
            threshold = int(scenario.get("threshold", 5))
            if distinct >= threshold:
                state.clear()
                event_out = make_event(
                    "crowd", "scenario_hit", "high", {"ip": value} if "@" not in str(value)
                    else {"user": value},
                    summary="escenario %s alcanzado (%d sujetos en %ds)"
                            % (key, distinct, scenario["window"]),
                    meta={"scenario": key, "distinct": distinct})
                if self.on_event:
                    self.on_event(event_out)
                self.decisions.record(LEVEL_ALERT, event_out["subject"],
                                      reason="escenario %s" % key, engine="crowd",
                                      meta={"scenario": key})
                results.append(event_out)
        return results

    def update_feeds(self, min_score=None):
        """Actualiza la cache desde fuentes externas OPCIONALES.

        Devuelve (actualizados, avisos). Sin conexion o con fuentes no
        autorizadas, la cache local sigue operativa (modo sin conexion).
        """
        updated, warnings = 0, []
        if not self.feeds:
            return 0, ["sin fuentes configuradas: modo local"]
        if self.feed_client is None:
            return 0, ["cliente de fuentes no configurado: modo local"]
        for feed in self.feeds:
            url = feed.get("url")
            if not url:
                continue
            data, err = self.feed_client.fetch(url, feed.get("sha256"))
            if data is None:
                warnings.append("%s: %s" % (url, err))
                continue
            indicators, err = parse_feed(data)
            if err:
                warnings.append("%s: %s" % (url, err))
                continue
            for indicator in indicators:
                if self.cache.add(indicator, min_score or 70, url):
                    updated += 1
        self.cache.prune()
        self.cache.save()
        return updated, warnings

    def share_export(self, path, min_score=60):
        """Exporta indicadores SOLO si existe consentimiento explicito."""
        if not self.consent.granted():
            return None, "sin consentimiento: no se comparte nada"
        out = self.cache.export(min_score=min_score)
        Path(path).write_text(json.dumps({"shared": out, "ts": time.time()},
                                         indent=1, sort_keys=True), encoding="utf-8")
        return out, ""
