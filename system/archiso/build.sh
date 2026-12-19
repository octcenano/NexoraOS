#!/usr/bin/env bash
# archiso/build.sh: ensambla el perfil archiso de NexoraOS a partir del releng
# de Arch y construye la ISO.
#
# Uso: build.sh [all|assemble|iso]   (por defecto: all)
#
# Requisitos (host o contenedor): archiso (perfil releng),
# python3 + python-build + python-installer + python-setuptools + python-wheel
# (wheel de la CLI nexora). Opcional: binarios Rust precompilados en
# system/desktop-rs/bin/ (nexora-sessiond, nexora-panel).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
REPO=$(cd "$ROOT/.." && pwd)
PROFILE="$ROOT/archiso/nexoraos"
REL=${NEXORA_RELENG_DIR:-/usr/share/archiso/configs/releng}
MODE=${1:-all}
DESKTOP_BIN="$ROOT/desktop-rs/bin"

case "$MODE" in
  all|assemble|iso) ;;
  *) echo "uso: $0 [all|assemble|iso]"; exit 2;;
esac

fail() { echo "[build.sh] ERROR: $*" >&2; exit 1; }
info() { echo "[build.sh] $*"; }

VERSION=$(python3 - "$REPO/nexora/__init__.py" <<'PY'
import re, sys
m = re.search(r'__version__ = "([^"]+)"', open(sys.argv[1]).read())
print(m.group(1) if m else "0.0.0")
PY
) || VERSION=0.0.0
ISO_LABEL=$(echo "$VERSION" | tr 'a-z.-' 'A-Z__')

if [[ $MODE == all || $MODE == assemble ]]; then
  [[ -d $REL ]] || { echo "se requiere archiso instalado (perfil releng en $REL)"; exit 1; }
  echo "[1/5] preparando directorios"
  rm -rf "$PROFILE" "$ROOT/work" "$ROOT/out"
  mkdir -p "$ROOT/work" "$ROOT/out"
  echo "[2/5] copiando perfil releng de archiso"
  cp -a "$REL" "$PROFILE"
  # Identidad propia de la ISO (nombre, editor y version sincronizada con la CLI).
  sed -i "s/^iso_name=.*/iso_name=\"nexoraos\"/" "$PROFILE/profiledef.sh"
  sed -i 's|^iso_publisher=.*|iso_publisher="NexoraOS <https://github.com/octcenano/NexoraOS>"|' "$PROFILE/profiledef.sh"
  sed -i "s/^iso_version=.*/iso_version=\"$VERSION\"/" "$PROFILE/profiledef.sh"
  sed -i "s/^iso_label=.*/iso_label=\"NEXORA_OS_${ISO_LABEL}\"/" "$PROFILE/profiledef.sh"
  sed -i 's/^install_dir=.*/install_dir="nexora"/' "$PROFILE/profiledef.sh"

  echo "[3/5] paquetes (lista propia minima) y consola serial"
  cat "$ROOT/archiso/packages.nexora" > "$PROFILE/packages.x86_64"
  # Consola serial (instalacion headless y pruebas QEMU): se anade a los
  # parametros de kernel de syslinux (BIOS) y de systemd-boot (UEFI).
  sed -i 's/^\([[:space:]]*APPEND \)/\1console=ttyS0,115200 /' "$PROFILE/syslinux/"*.cfg 2>/dev/null || true
  sed -i 's/^options /options console=ttyS0,115200 /' "$PROFILE/loader/entries/"*.conf 2>/dev/null || true
  # Autologin root por serial, igual que el autologin de tty1 del releng.
  mkdir -p "$PROFILE/airootfs/etc/systemd/system/serial-getty@ttyS0.service.d"
  cat > "$PROFILE/airootfs/etc/systemd/system/serial-getty@ttyS0.service.d/autologin.conf" <<'CONF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty -o '-p -- \\u' --autologin root --noclear ttyS0 115200,57600,38400,9600 vt220
CONF

  echo "[4/5] herramientas NexoraOS, CLI Python y escritorio"
  # Overlay propio del perfil: nexora-installer y bienvenida del live.
  cp -a "$ROOT/archiso/airootfs/." "$PROFILE/airootfs/"
  TOOLS="$PROFILE/airootfs/usr/lib/nexora/tools"
  mkdir -p "$TOOLS" "$PROFILE/airootfs/usr/local/bin"
  # system/ es la fuente canonica: tools/<componente>/nexora-<componente> (+ units/).
  # Se copia con cp -a por componente (sin archiso, desktop-rs ni docs).
  for src in "$REPO/system"/*/; do
    name=$(basename "$src")
    case "$name" in
      archiso|desktop-rs|docs|packaging|work|out) continue;;
    esac
    cp -a "$src" "$TOOLS/$name"
  done
  # Compatibilidad con rutas historicas /usr/lib/nexora/<componente>/...
  for d in "$TOOLS"/*/; do
    name=$(basename "$d")
    ln -sfn "tools/$name" "$PROFILE/airootfs/usr/lib/nexora/$name"
  done
  # CLI de Python (nexora): wheel compilado e instalado en el airootfs;
  # el wheel se conserva para que nexora-installer lo instale en el sistema destino.
  mkdir -p "$PROFILE/airootfs/usr/lib/nexora/wheel"
  (cd "$REPO" && python3 -m build --wheel --no-isolation --outdir "$ROOT/work/dist")
  WHEEL=$(find "$ROOT/work/dist" -maxdepth 1 -name 'nexora_os-*.whl' -print -quit)
  [[ -n "$WHEEL" ]] || fail "no se genero el wheel de nexora-os"
  python3 -m installer --destdir "$PROFILE/airootfs" --prefix /usr "$WHEEL"
  cp "$WHEEL" "$PROFILE/airootfs/usr/lib/nexora/wheel/"
  # Escritorio: capa Nexora sobre XFCE (sesion, tema, autostart).
  mkdir -p "$PROFILE/airootfs/usr/lib/nexora/desktop" \
           "$PROFILE/airootfs/etc/xdg/autostart" \
           "$PROFILE/airootfs/usr/share/themes"
  cp -a "$REPO/packaging/xfce/." "$PROFILE/airootfs/usr/lib/nexora/desktop/"
  cp -a "$REPO/packaging/xfce/autostart/." "$PROFILE/airootfs/etc/xdg/autostart/"
  cp -a "$REPO/packaging/xfce/themes/." "$PROFILE/airootfs/usr/share/themes/"
  # Binarios Rust de Nexora Desktop: se usan los precompilados en
  # desktop-rs/bin/ si existen; si hay cargo se compilan (sessiond siempre;
  # panel solo si hay GTK3 y pkg-config en el host).
  mkdir -p "$DESKTOP_BIN"
  if [[ -f "$REPO/system/desktop-rs/Cargo.toml" ]] && command -v cargo >/dev/null 2>&1; then
    if ! compgen -G "$DESKTOP_BIN/nexora-sessiond" > /dev/null; then
      if (cd "$REPO/system/desktop-rs" && cargo build --release -p nexora-sessiond); then
        cp "$REPO/system/desktop-rs/target/release/nexora-sessiond" "$DESKTOP_BIN/"
      fi
    fi
    if ! compgen -G "$DESKTOP_BIN/nexora-panel" > /dev/null; then
      if pkg-config --exists gtk+-3.0 2>/dev/null \
         && (cd "$REPO/system/desktop-rs" && cargo build --release -p nexora-panel); then
        cp "$REPO/system/desktop-rs/target/release/nexora-panel" "$DESKTOP_BIN/"
      fi
    fi
  fi
  if compgen -G "$DESKTOP_BIN/nexora-*" > /dev/null; then
    install -m 755 "$DESKTOP_BIN"/nexora-* "$PROFILE/airootfs/usr/local/bin/"
    info "binarios Rust de Nexora Desktop incluidos: $(ls "$DESKTOP_BIN" | tr '\n' ' ')"
  else
    info "sin binarios Rust de Nexora Desktop (ni precompilados ni compilables aqui)"
  fi
  # Enlaces de CLI y permisos.
  chmod +x "$PROFILE/airootfs/usr/local/bin/nexora-installer"
  chmod +x "$DESKTOP_BIN"/nexora-* 2>/dev/null || true
  find "$TOOLS" -type d -name __pycache__ -prune -exec rm -rf {} +
  find "$TOOLS" -type f -name '*.pyc' -delete
  find "$TOOLS" -type f -name 'nexora-*' ! -path '*/units/*' -exec chmod +x {} +
  while IFS= read -r -d '' b; do
    rel=${b#"$TOOLS"/}
    ln -sfn "/usr/lib/nexora/tools/$rel" "$PROFILE/airootfs/usr/local/bin/$(basename "$b")"
  done < <(find "$TOOLS" -type f -name 'nexora-*' ! -path '*/units/*' -print0)
  bash -n "$PROFILE/profiledef.sh" || fail "profiledef.sh invalido"
  bash -n "$PROFILE/airootfs/usr/local/bin/nexora-installer" || fail "nexora-installer invalido"
  echo "perfil ensamblado en $PROFILE (version $VERSION)"
fi

if [[ $MODE == all || $MODE == iso ]]; then
  command -v mkarchiso >/dev/null 2>&1 || { echo "mkarchiso no disponible"; exit 1; }
  echo "[5/5] generando ISO con mkarchiso"
  mkarchiso -v -w "$ROOT/work" -o "$ROOT/out" "$PROFILE"
  ls -lh "$ROOT/out"
fi
