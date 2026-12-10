"""Niveles de respuesta, registro de decisiones y restricciones temporales.

Niveles (coordinados por Guardian Core):
  1 observacion   2 alerta   3 correlacion/evaluacion
  4 solicitud de confirmacion   5 restriccion temporal   6 reversion

Toda restriccion es reversible, caduca y queda registrada. Sin nftables y
privilegios la restriccion se registra como propuesta (enforced: false) y se
lo indica honestamente en el estado.
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

LEVEL_OBSERVE = 1
LEVEL_ALERT = 2
LEVEL_CORRELATE = 3
LEVEL_CONFIRM = 4
LEVEL_RESTRICT = 5
LEVEL_REVERT = 6

LEVEL_NAMES = {
    LEVEL_OBSERVE: "observacion",
    LEVEL_ALERT: "alerta",
    LEVEL_CORRELATE: "correlacion",
    LEVEL_CONFIRM: "confirmacion",
    LEVEL_RESTRICT: "restriccion",
    LEVEL_REVERT: "reversion",
}

DEFAULT_TTL = 900  # 15 minutos; toda restriccion caduca sola

NFT_TABLE = "nexora_guardian"
NFT_SET_V4 = "guardian_bans4"
NFT_SET_V6 = "guardian_bans6"


def _nft_available():
    return bool(shutil.which("nft")) and os.geteuid() == 0


class DecisionLog:
    """Registro append-only de decisiones (JSONL) con caducidad."""

    def __init__(self, root=None):
        self.root = Path(root) if root else None
        self.path = self.root / "decisions.jsonl"

    def record(self, level, subject, reason, *, engine="core", ttl=0,
               enforced=False, enforce_detail="", event_id=None, meta=None,
               ts=None):
        ts = time.time() if ts is None else float(ts)
        entry = {
            "ts": ts,
            "level": level,
            "level_name": LEVEL_NAMES.get(level, str(level)),
            "engine": engine,
            "subject": subject,
            "reason": str(reason)[:300],
            "ttl": int(ttl),
            "expires_at": (ts + int(ttl)) if ttl else None,
            "enforced": bool(enforced),
            "enforce_detail": enforce_detail,
            "event_id": event_id,
            "meta": dict(meta or {}),
            "status": "activa" if ttl else ("cerrada" if level == LEVEL_REVERT else "informativa"),
        }
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
        return entry

    def read(self):
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def active_restrictions(self, now=None):
        now = time.time() if now is None else now
        latest = {}
        for entry in self.read():
            if entry.get("level") != LEVEL_RESTRICT or not entry.get("ttl"):
                continue  # las entradas informativas (ttl 0) no son restricciones
            key = json.dumps(entry.get("subject", {}), sort_keys=True)
            latest[key] = entry
        active = []
        for entry in latest.values():
            if entry.get("expires_at") is None:
                continue
            if entry["expires_at"] > now and entry.get("status") == "activa":
                active.append(entry)
        return active

    def expired_restrictions(self, now=None):
        """Restricciones cuyo plazo ha vencido y aun no se han revertido."""
        now = time.time() if now is None else now
        restricts = {}
        reverted = set()
        for entry in self.read():
            key = json.dumps(entry.get("subject", {}), sort_keys=True)
            if entry.get("level") == LEVEL_RESTRICT and entry.get("ttl"):
                restricts.setdefault(key, []).append(entry)
            elif entry.get("level") == LEVEL_REVERT:
                reverted.add(key)
        expired = []
        for key, entries in restricts.items():
            if key in reverted:
                continue
            last = max(entries, key=lambda e: e["ts"])
            if last.get("expires_at") is not None and last["expires_at"] <= now:
                expired.append(last)
        return expired


class Enforcement:
    """Aplicacion de restricciones via nftables con timeout nativo.

    El filtro usa un set con `timeout`, de modo que el kernel elimina la
    entrada aunque el proceso muera: la caducidad es inherente. La reversion
    manual (nivel 6) elimina el elemento antes de tiempo.
    """

    def __init__(self, available=None):
        self._available = available

    def available(self):
        if self._available is None:
            self._available = _nft_available()
        return self._available

    def apply(self, ip, ttl):
        if not self.available():
            return False, "nft no disponible o sin privilegios: restriccion registrada, no aplicada"
        if self._ensure_table() is False:
            return False, "no se pudo preparar la tabla nft"
        family = NFT_SET_V6 if ":" in ip else NFT_SET_V4
        r = subprocess.run(
            ["nft", "add", "element", "inet", NFT_TABLE, family,
             "{ %s timeout %ds }" % (ip, int(ttl))],
            capture_output=True, text=True)
        if r.returncode != 0:
            return False, "nft rechazo la entrada: %s" % r.stderr.strip()[:200]
        return True, "bloqueo nft con timeout %ds" % int(ttl)

    def revert(self, ip):
        if not self.available():
            return False, "nft no disponible: nada que revertir en el kernel"
        family = NFT_SET_V6 if ":" in ip else NFT_SET_V4
        r = subprocess.run(
            ["nft", "delete", "element", "inet", NFT_TABLE, family,
             "{ %s }" % ip],
            capture_output=True, text=True)
        return r.returncode == 0, r.stderr.strip()[:200] or "eliminado"

    def _ensure_table(self):
        subprocess.run(["nft", "add", "table", "inet", NFT_TABLE],
                       capture_output=True, text=True)
        for family in (NFT_SET_V4, NFT_SET_V6):
            subprocess.run(
                ["nft", "add", "set", "inet", NFT_TABLE, family,
                 "{ type ipv4_addr; flags timeout; }" if family == NFT_SET_V4
                 else "{ type ipv6_addr; flags timeout; }"],
                capture_output=True, text=True)
        # Reglas de descarte idempotentes (una por familia).
        for family, setname in (("ip", NFT_SET_V4), ("ip6", NFT_SET_V6)):
            subprocess.run(
                ["nft", "insert", "rule", "inet", NFT_TABLE, "input",
                 "%s saddr @%s drop" % (family, setname)],
                capture_output=True, text=True)
        return True


def evaluate_level(score, *, local_evidence, occurrences, correlated,
                   pending_confirmation=False):
    """Politica coordinada de niveles.

    - score bajo: observacion.
    - evidencia local repetida o correlada: alerta/correlacion.
    - restriccion: exige evidencia local (nunca solo intel externa) y
      puntuacion >= RESTRICT_RISK; si hay una restriccion previa activa para
      el mismo sujeto se solicita confirmacion en lugar de re-bloquear.
    """
    from .risk import RESTRICT_RISK

    if score < 30:
        return LEVEL_OBSERVE
    if pending_confirmation:
        return LEVEL_CONFIRM
    if score >= RESTRICT_RISK and local_evidence and occurrences >= 3:
        return LEVEL_RESTRICT
    if correlated:
        return LEVEL_CORRELATE
    if score >= 45:
        return LEVEL_ALERT
    return LEVEL_OBSERVE
