"""Esquema comun de eventos y bus de eventos de Nexora Guardian.

Todos los motores publican eventos con este esquema en un bus JSONL
append-only. Guardian Core es el unico consumidor que evalua, puntua y
decide; asi se evita que cuatro motores procesen los mismos eventos.
"""
import hashlib
import json
import os
import time
from pathlib import Path

SEVERITIES = ("info", "low", "medium", "high", "critical")

SEVERITY_BASE_RISK = {"info": 5, "low": 15, "medium": 35, "high": 60, "critical": 85}

DEFAULT_BUS_NAME = "events.jsonl"


def state_root(env=None):
    """Directorio de estado: /var/lib/nexora/guardian o fallback de usuario."""
    env = env if env is not None else os.environ
    root = env.get("NEXORA_GUARDIAN_STATE_DIR")
    if root:
        path = Path(root)
    else:
        path = Path("/var/lib/nexora/guardian")
        if not _writable(path.parent):
            path = Path.home() / ".local/state/nexora/guardian"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _writable(directory):
    return os.access(directory, os.W_OK | os.X_OK)


def _normalize_subject(subject):
    if not isinstance(subject, dict):
        return {}
    out = {}
    for key in ("ip", "user", "pid", "exe", "comm", "host", "port", "proto"):
        if key in subject and subject[key] is not None:
            out[key] = subject[key]
    return out


def make_event(source, kind, severity, subject=None, summary="", raw=None,
               meta=None, ts=None):
    """Crea un evento conforme al esquema comun de Guardian.

    La identidad (dedup) deriva de source+kind+subject normalizado; el mismo
    hecho repetido produce el mismo id y Guardian Core lo cuenta como
    repeticion en lugar de evento nuevo.
    """
    if severity not in SEVERITIES:
        raise ValueError("severidad invalida: %r" % (severity,))
    ts = time.time() if ts is None else float(ts)
    subject = _normalize_subject(subject)
    identity = "%s|%s|%s" % (source, kind, json.dumps(subject, sort_keys=True))
    return {
        "id": hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24],
        "ts": ts,
        "source": source,
        "kind": kind,
        "severity": severity,
        "subject": subject,
        "summary": str(summary)[:500],
        "raw": ("" if raw is None else str(raw)[:2000]),
        "meta": dict(meta or {}),
    }


def dedup_key(event):
    subject = event.get("subject", {})
    return "%s:%s" % (event.get("kind"), subject_key(event))


def subject_key(event):
    """Identidad del sujeto sin el tipo de evento: correlaciona entre motores
    distintos que observan al mismo sujeto (misma IP, usuario o proceso)."""
    subject = event.get("subject", {})
    return str(subject.get("ip") or subject.get("user") or subject.get("pid")
               or subject.get("exe") or "-")


class EventBus:
    """Bus JSONL append-only con un solo evaluador (Guardian Core)."""

    def __init__(self, root=None, name=DEFAULT_BUS_NAME):
        self.root = Path(root) if root else state_root()
        self.path = self.root / name

    def publish(self, event):
        line = json.dumps(event, ensure_ascii=False, sort_keys=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return event

    def read(self, after_byte=0):
        """Lee el bus desde un offset de bytes (consumo incremental)."""
        if not self.path.exists():
            return [], 0
        size = self.path.stat().st_size
        if after_byte > size:
            after_byte = 0  # el bus se rotó/truncó: relectura completa
        events = []
        with open(self.path, "rb") as fh:
            fh.seek(after_byte)
            data = fh.read()
        for line in data.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line.decode("utf-8")))
            except (ValueError, UnicodeDecodeError):
                continue
        return events, size

    def rotate(self, max_bytes=5 * 1024 * 1024, keep=1):
        if not self.path.exists() or self.path.stat().st_size < max_bytes:
            return False
        rotated = self.path.with_suffix(".jsonl.1")
        if rotated.exists():
            rotated.unlink()
        self.path.rename(rotated)
        return True
