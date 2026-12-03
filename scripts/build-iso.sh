#!/usr/bin/env bash
# Compila la CLI de NEXORA OS (wheel), ejecuta los tests y genera la ISO live
# con el perfil canonico (system/archiso, ensamblado desde el releng).
# Uso: ./scripts/build-iso.sh [--skip-tests]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKIP_TESTS=false
if [[ "${1:-}" == "--skip-tests" ]]; then
  SKIP_TESTS=true
fi

fail() { echo "[build-iso] ERROR: $*" >&2; exit 1; }
info() { echo "[build-iso] $*"; }

# --- comprobaciones previas -------------------------------------------------
command -v python3 >/dev/null 2>&1 || fail "python3 no esta en el PATH."
python3 -m build --version >/dev/null 2>&1 || fail "falta 'python3 -m build' (pacman -S python-build)."
[[ -f "$ROOT/system/archiso/build.sh" ]] || fail "falta system/archiso/build.sh (perfil canonico)."
[[ -f "$ROOT/system/archiso/packages.nexora" ]] || fail "falta system/archiso/packages.nexora."

cd "$ROOT"

# --- build y tests ----------------------------------------------------------
if [[ "$SKIP_TESTS" == false ]]; then
  info "Ejecutando tests..."
  python3 -m unittest discover -s tests
fi

info "Construyendo ISO con el perfil canonico system/archiso..."
if [[ $EUID -ne 0 ]]; then
  fail "mkarchiso requiere root: ejecute 'sudo ./scripts/build-iso.sh'."
fi

# --- ISO --------------------------------------------------------------------
if ! command -v mkarchiso >/dev/null 2>&1; then
  info "archiso no instalado: se omite la ISO (pacman -S archiso para habilitarla)."
  exit 0
fi

bash "$ROOT/system/archiso/build.sh" all

# --- verificacion posterior -------------------------------------------------
ISO="$(find "$ROOT/system/out" -maxdepth 1 -name '*.iso' -print -quit)"
[[ -n "$ISO" ]] || fail "mkarchiso termino pero no hay .iso en system/out/."
info "Verificando la ISO generada: $ISO"
ls -lh "$ISO"
sha256sum "$ISO" | tee "$ISO.sha256"
if command -v file >/dev/null 2>&1; then
  file "$ISO" | grep -q "DOS/MBR boot sector\|ISO 9660" || fail "la ISO no parece una imagen ISO 9660 valida."
fi
info "Verificacion de arranque real (QEMU/hardware): use scripts/test-iso-boot.sh antes de distribuir."
info "ISO lista en $ISO (checksum en $ISO.sha256)"
