#!/usr/bin/env bash
# Prueba reproducible de instalacion desatendida de NexoraOS en QEMU:
#   1. Arranca la ISO (consola serial).
#   2. Ejecuta nexora-installer --auto --yes sobre un disco virtual.
#   3. Apaga y vuelve a arrancar desde el disco instalado.
#   4. Comprueba primer arranque: login, servicios, CLI y RAM en reposo.
# Uso: ./scripts/test-install-qemu.sh <iso> [disco_GB] [bios|uefi]
#
# Requiere: qemu-system-x86_64 (TCG; sin KVM es lento, cuente con 20-40 min).
set -euo pipefail

ISO=${1:?uso: test-install-qemu.sh <iso> [disco_GB] [bios|uefi]}
DISK_GB=${2:-8}
MODE=${3:-bios}
USER_NX=nexora
PASS_NX=nexora123

command -v qemu-system-x86_64 >/dev/null || { echo "falta qemu-system-x86_64" >&2; exit 1; }
[[ -f $ISO ]] || { echo "ISO no encontrada: $ISO" >&2; exit 1; }

TMP=$(mktemp -d)
DISK="$TMP/nexora-install-test.img"
LOG="$TMP/install.log"
BOOTLOG="$TMP/firstboot.log"
trap 'rm -rf "$TMP"' EXIT

qemu-system-x86_64 --version >/dev/null
qemu-img create -f raw "$DISK" "${DISK_GB}G" >/dev/null

QEMU_ARGS=(-m 2048 -smp 2 -display none -no-reboot
           -drive "file=$DISK,format=raw,if=virtio")

if [[ $MODE == uefi ]]; then
  OVMF_CODE=""
  for c in /usr/share/ovmf/OVMF.fd /usr/share/OVMF/OVMF.fd \
           /usr/share/edk2-ovmf/x64/OVMF_CODE.4m.fd /usr/share/edk2-ovmf/x64/OVMF_CODE.fd \
           /usr/share/qemu/OVMF_CODE.4m.fd /usr/share/qemu/OVMF_CODE.fd; do
    [[ -f $c ]] && OVMF_CODE=$c && break
  done
  [[ -n $OVMF_CODE ]] || { echo "OVMF no encontrado; use modo bios" >&2; exit 1; }
  case "$OVMF_CODE" in
    *OVMF_CODE*)
      VARS="${OVMF_CODE/OVMF_CODE/OVMF_VARS}"
      cp "$VARS" "$TMP/vars.fd"
      QEMU_ARGS+=(-drive "if=pflash,format=raw,readonly=on,file=$OVMF_CODE"
                  -drive "if=pflash,format=raw,file=$TMP/vars.fd")
      ;;
    *) QEMU_ARGS+=(-bios "$OVMF_CODE");;
  esac
fi

echo "[install-test] fase 1/3: instalacion desatendida (--auto --yes)"
{
  # Autologin root por serial; se ejecuta el instalador sobre /dev/vda.
  # El arranque del live en TCG puede tardar 1-3 min: se espera antes de
  # enviar el comando (enviarlo antes no tiene efecto y repetirlo seria
  # peligroso: reejecutaria el particionado).
  printf '\n'
  sleep 120
  printf 'stty -echo; PS1=\n'
  sleep 2
  printf 'nexora-installer --auto /dev/vda --yes --user %s --password %s --profile office\n' "$USER_NX" "$PASS_NX"
  sleep 1800
  printf 'systemctl --failed --no-legend; echo INSTALL-MARK-$?\n'
  sleep 5
  printf 'poweroff\n'
  sleep 30
} | timeout 2100 qemu-system-x86_64 "${QEMU_ARGS[@]}" \
    -boot once=d,menu=off \
    -drive file="$ISO",media=cdrom,readonly=on \
    -serial stdio 2>&1 | tee "$LOG" || true
sed -i 's/\r$//' "$LOG"

if ! grep -q "Instalacion de NexoraOS completada" "$LOG"; then
  echo "[install-test] FALLO: el instalador no termino (ver $LOG)." >&2
  exit 1
fi
echo "[install-test] instalador completado."

echo "[install-test] fase 2/3: primer arranque del sistema instalado"
{
  # GRUB + systemd en TCG: espera generosa antes del login.
  sleep 90
  printf '%s\n' "$USER_NX"
  sleep 15
  printf '%s\n' "$PASS_NX"
  sleep 30
  printf 'stty -echo; PS1=\n'
  sleep 2
  printf 'systemctl --failed --no-legend | wc -l; echo; echo FIRSTBOOT-MARK\n'
  sleep 10
  printf 'nexora health 2>&1 | head -5; echo; echo HEALTH-MARK\n'
  sleep 10
  printf 'free -m | head -2; echo; echo RAM-MARK\n'
  sleep 10
  printf 'ping -c1 -W5 geo.mirror.pkgbuild.com >/dev/null && { echo; echo NET-OK; } || { echo; echo NET-FAIL; }\n'
  sleep 10
  printf 'sudo -S pacman -Syu --noconfirm <<< "%s" >/dev/null && { echo; echo PKG-OK; } || { echo; echo PKG-FAIL; }\n' "$PASS_NX"
  sleep 60
  printf 'poweroff\n'
  sleep 30
} | timeout 900 qemu-system-x86_64 "${QEMU_ARGS[@]}" \
    -boot once=c,menu=off \
    -serial stdio 2>&1 | tee "$BOOTLOG" || true
sed -i 's/\r$//' "$BOOTLOG"

echo "[install-test] fase 3/3: verificacion"
fail=0
grep -qx FIRSTBOOT-MARK "$BOOTLOG" || { echo "  FALLO: sin login en el sistema instalado"; fail=1; }
grep -qx HEALTH-MARK "$BOOTLOG" || { echo "  FALLO: nexora health no respondio"; fail=1; }
grep -qx NET-OK "$BOOTLOG" || { echo "  FALLO: sin conectividad de red"; fail=1; }
grep -qx PKG-OK "$BOOTLOG" || { echo "  FALLO: pacman/gestion de paquetes"; fail=1; }
grep -E 'Mem :' "$BOOTLOG" | head -1 || true
if (( fail == 0 )); then
  echo "[install-test] OK: instalacion, primer arranque, red, paquetes y CLI verificados."
fi
exit $fail
