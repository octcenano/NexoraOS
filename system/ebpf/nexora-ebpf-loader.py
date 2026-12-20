#!/usr/bin/env python3
"""nexora-ebpf-loader: carga, consume y consulta los programas eBPF de NexoraOS.

NX-EBPF-01: rutas absolutas desde este fichero, BPFS verificado, codigo de
salida real de bpftool y verificacion de pins. "load" solo termina con 0 si
los programas quedaron anclados."""
import argparse
import subprocess
import sys
from pathlib import Path

PIN = Path("/sys/fs/bpf/nexora")
OBJ = Path(__file__).resolve().parent / "sentinel.bpf.o"


def sh(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def bpffs_ready():
    if not PIN.parent.exists():
        return False, "/sys/fs/bpf no existe (kernel sin BPFS)"
    with open("/proc/mounts", encoding="utf-8") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) >= 3 and parts[1] == "/sys/fs/bpf" and parts[2] == "bpf":
                return True, ""
    return False, "/sys/fs/bpf no esta montado como bpffs"


def probes_dir():
    return PIN / "probes"


def load_all():
    ok, why = bpffs_ready()
    if not ok:
        print("[ebpf] ERROR: %s" % why, file=sys.stderr)
        return 1
    if not OBJ.is_file():
        print("[ebpf] ERROR: objeto BPF no encontrado: %s (no se construyo o no se empaqueto)" % OBJ,
              file=sys.stderr)
        return 1
    probes = probes_dir()
    probes.mkdir(parents=True, exist_ok=True)
    r = sh(["bpftool", "prog", "loadall", str(OBJ), str(probes)])
    if r.stdout:
        print(r.stdout)
    if r.stderr:
        print(r.stderr, file=sys.stderr)
    if r.returncode != 0:
        print("[ebpf] ERROR: bpftool fallo (codigo %d); modo degradado explicito" % r.returncode,
              file=sys.stderr)
        return 1
    pinned = sorted(p.name for p in probes.iterdir())
    if not pinned:
        print("[ebpf] ERROR: bpftool termino sin dejar programas anclados", file=sys.stderr)
        return 1
    print("[ebpf] programas anclados: %s" % ", ".join(pinned))
    return 0


def consume():
    probes = probes_dir()
    if not probes.is_dir() or not any(probes.iterdir()):
        print("sin programas anclados en %s (modo degradado explicito: /proc)" % PIN)
        return 1
    r = sh(["bpftool", "map", "dump", "pinned", str(PIN / "events")])
    if r.returncode != 0:
        print("[ebpf] ERROR: no se pudo leer el mapa de eventos: %s" % r.stderr.strip()[:200],
              file=sys.stderr)
        return 1
    print(r.stdout[:4000] or "(sin eventos)")
    return 0


def status():
    """Inspecciona los pins reales; no inventa estado a partir de listas genericas."""
    probes = probes_dir()
    if not probes.is_dir() or not any(probes.iterdir()):
        print("sin programas eBPF anclados en %s (proteccion no activa)" % PIN)
        return 1
    for p in sorted(probes.iterdir()):
        print("pin: %s" % p)
    return 0


def main():
    parser = argparse.ArgumentParser(prog="nexora-ebpf-loader")
    parser.add_argument("cmd", choices=["load", "consume", "status"])
    args = parser.parse_args()
    if args.cmd == "load":
        return load_all()
    if args.cmd == "consume":
        return consume()
    return status()


if __name__ == "__main__":
    sys.exit(main())
