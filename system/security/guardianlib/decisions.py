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
        """Restricciones cuyo plazo ha vencido y aun no se han revertido.

        NX-GRD-05: una reversion solo anula la restriccion creada antes de
        ella. Una reversion antigua del mismo sujeto no invalida una
        restriccion posterior: se evalua por orden temporal."""
        now = time.time() if now is None else now
        restricts = []
        reverts = []
        for entry in self.read():
            if entry.get("level") == LEVEL_RESTRICT and entry.get("ttl"):
                restricts.append(entry)
            elif entry.get("level") == LEVEL_REVERT:
                reverts.append(entry)
        expired = []
        for entry in restricts:
            expires = entry.get("expires_at")
            if expires is None or expires > now:
                continue
            subject = json.dumps(entry.get("subject", {}), sort_keys=True)
            reverted_after = any(
                json.dumps(r.get("subject", {}), sort_keys=True) == subject
                and float(r.get("ts", 0)) >= float(entry.get("ts", 0))
                for r in reverts
            )
            if not reverted_after:
                expired.append(entry)
        return expired


class Enforcement:
    """Aplicacion de restricciones via nftables con timeout nativo.

    El filtro usa un set con `timeout`, de modo que el kernel elimina la
    entrada aunque el proceso muera: la caducidad es inherente. La reversion
    manual (nivel 6) elimina el elemento antes de tiempo.

    NX-GRD-02: enforced=true solo se informa si la cadena de filtrado con hook
    de entrada existe realmente en el kernel y sus reglas referencian los sets.
    """

    def __init__(self, available=None):
        self._available = available

    def available(self):
        if self._available is None:
            self._available = _nft_available()
        return self._available

    def _nft(self, args, stdin=None):
        return subprocess.run(["nft"] + args, input=stdin,
                              capture_output=True, text=True)

    def _table_exists(self):
        return self._nft(["list", "table", "inet", NFT_TABLE]).returncode == 0

    def _chain_verified(self):
        r = self._nft(["list", "chain", "inet", NFT_TABLE, "input"])
        if r.returncode != 0:
            return False
        body = r.stdout
        return ("hook input" in body
                and "@" + NFT_SET_V4 in body
                and "@" + NFT_SET_V6 in body)

    def apply(self, ip, ttl):
        if not self.available():
            return False, "nft no disponible o sin privilegios: restriccion registrada, no aplicada"
        if not self._ensure_table():
            return False, "no se pudo preparar y verificar la cadena nftables; restriccion registrada, no aplicada"
        family = NFT_SET_V6 if ":" in ip else NFT_SET_V4
        r = self._nft(["add", "element", "inet", NFT_TABLE, family,
                       "{ %s timeout %ds }" % (ip, int(ttl))])
        if r.returncode != 0:
            return False, "nft rechazo la entrada: %s" % r.stderr.strip()[:200]
        return True, "bloqueo nft con timeout %ds" % int(ttl)

    def revert(self, ip):
        if not self.available():
            return False, "nft no disponible: nada que revertir en el kernel"
        family = NFT_SET_V6 if ":" in ip else NFT_SET_V4
        r = self._nft(["delete", "element", "inet", NFT_TABLE, family,
                       "{ %s }" % ip])
        if r.returncode == 0:
            return True, "eliminado"
        if "no such" in r.stderr.lower() or "not exist" in r.stderr.lower():
            return True, "la entrada ya no existia"
        return False, r.stderr.strip()[:200]

    def _ensure_table(self):
        """Crea tabla, sets y cadena con hook de entrada; verifica el resultado.

        Devuelve True solo si `nft list chain` confirma la cadena input con
        sus dos reglas de descarte. Nunca devuelve True por omision."""
        if not self._table_exists():
            ruleset = (
                "table inet %s {\n"
                "  set %s { type ipv4_addr; flags timeout; }\n"
                "  set %s { type ipv6_addr; flags timeout; }\n"
                "  chain input {\n"
                "    type filter hook input priority -10; policy accept;\n"
                "    ip saddr @%s drop\n"
                "    ip6 saddr @%s drop\n"
                "  }\n"
                "}\n"
            ) % (NFT_TABLE, NFT_SET_V4, NFT_SET_V6, NFT_SET_V4, NFT_SET_V6)
            r = self._nft(["-f", "-"], stdin=ruleset)
            if r.returncode != 0:
                return False
        else:
            # Tabla ya presente (posiblemente de un arranque anterior): crear
            # de forma idempotente lo que falte y verificar al final.
            self._nft(["add", "set", "inet", NFT_TABLE, NFT_SET_V4,
                       "{ type ipv4_addr; flags timeout; }"])
            self._nft(["add", "set", "inet", NFT_TABLE, NFT_SET_V6,
                       "{ type ipv6_addr; flags timeout; }"])
            if not self._chain_verified():
                r = self._nft(["add", "chain", "inet", NFT_TABLE, "input",
                               "{ type filter hook input priority -10; policy accept; }"])
                if r.returncode != 0:
                    return False
                for setname in (NFT_SET_V4, NFT_SET_V6):
                    fam = "ip" if setname == NFT_SET_V4 else "ip6"
                    r = self._nft(["add", "rule", "inet", NFT_TABLE, "input",
                                   "%s saddr @%s drop" % (fam, setname)])
                    if r.returncode != 0:
                        return False
        return self._chain_verified()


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
