#!/usr/bin/env bash
# Prueba reproducible de arranque de la ISO NexoraOS en QEMU.
# Uso: ./scripts/test-iso-boot.sh <iso> [uefi|bios] [segundos]
#
# Requiere: qemu-system-x86_64. Para UEFI: OVMF (paquete ovmf/edk2-ovmf).
# La ISO lleva consola serial (console=ttyS0,115200) y autologin root por
# serial, de modo que la prueba funciona sin entorno grafico.
set -euo pipefail

ISO=${1:?uso: test-iso-boot.sh <iso> [uefi|bios] [segundos]}
MODE=${2:-uefi}
SECONDS_MAX=${3:-600}

[[ -f $ISO ]] || { echo "ISO no encontrada: $ISO" >&2; exit 1; }
command -v qemu-system-x86_64 >/dev/null || { echo "falta qemu-system-x86_64" >&2; exit 1; }

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

QEMU_ARGS=(-m 2048 -smp 2 -display none -serial stdio -no-reboot
           -drive "file=$ISO,media=cdrom,readonly=on")

if [[ $MODE == uefi ]]; then
  OVMF_CODE=""
  for c in /usr/share/ovmf/OVMF.fd /usr/share/OVMF/OVMF.fd \
           /usr/share/edk2-ovmf/x64/OVMF_CODE.4m.fd /usr/share/edk2-ovmf/x64/OVMF_CODE.fd \
           /usr/share/qemu/OVMF_CODE.4m.fd /usr/share/qemu/OVMF_CODE.fd; do
    [[ -f $c ]] && OVMF_CODE=$c && break
  done
  if [[ -z $OVMF_CODE ]]; then
    echo "OVMF no encontrado: instale ovmf (UEFI) o use: $0 <iso> bios" >&2
    exit 1
  fi
  case "$OVMF_CODE" in
    *OVMF_CODE*)
      VARS="${OVMF_CODE/OVMF_CODE/OVMF_VARS}"
      cp "$VARS" "$TMP/vars.fd"
      QEMU_ARGS+=(-drive "if=pflash,format=raw,readonly=on,file=$OVMF_CODE"
                  -drive "if=pflash,format=raw,file=$TMP/vars.fd")
      ;;
    *)
      QEMU_ARGS+=(-bios "$OVMF_CODE")
      ;;
  esac
  echo "[boot-test] UEFI con $OVMF_CODE"
else
  echo "[boot-test] BIOS (SeaBIOS)"
fi

echo "[boot-test] arrancando ($MODE). Marcas esperadas en el log serial:"
echo "  - 'Booting from'/'GRUB'         (cargador)"
echo "  - 'Welcome to Arch Linux'       (live initramfs)"
echo "  - 'nexora-installer' / prompt   (autologin root en ttyS0)"
echo "[boot-test] se corta a los ${SECONDS_MAX}s; el resultado se evalua por el log."

timeout "$SECONDS_MAX" qemu-system-x86_64 "${QEMU_ARGS[@]}" 2>&1 | tee "$TMP/serial.log" || true

status=1
if grep -qE 'Welcome to|Arch Linux' "$TMP/serial.log" && \
   grep -qE 'root@|nexora-installer|\[root@' "$TMP/serial.log"; then
  status=0
  echo "[boot-test] OK: la ISO arranco en modo $MODE y llego al live con autologin."
else
  echo "[boot-test] FALLO: no se alcanzo el live en $MODE (ver log arriba)."
fi
exit $status
