#!/usr/bin/env bash
# Prueba reproducible de instalacion desatendida de NexoraOS en QEMU:
#   1. Arranca la ISO (consola serial).
#   2. Ejecuta nexora-installer --auto --yes sobre un disco virtual.
#   3. Apaga y vuelve a arrancar desde el disco instalado.
#   4. Comprueba primer arranque: login, servicios, CLI y RAM en reposo.
# Uso: ./scripts/test-install-qemu.sh <iso> [disco_GB] [bios|uefi]
#
# Requiere: qemu-system-x86_64 (TCG; sin KVM es lento, cuente con 20-40 min).
# NX-QA-01: cada comprobacion emite un resultado con codigo y la verificacion
# final exige valores concretos; las marcas sin comprobacion no cuentan.
# NX-QA-02: la RAM se lee con 'free -m' (linea Mem:) y se valida contra un
# presupuesto configurable (RAM_BUDGET_MB, 600 por defecto).
set -euo pipefail

ISO=${1:?uso: test-install-qemu.sh <iso> [disco_GB] [bios|uefi]}
DISK_GB=${2:-8}
MODE=${3:-bios}
USER_NX=nexora
PASS_NX=nexora123
RAM_BUDGET_MB=${RAM_BUDGET_MB:-600}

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
  # NX-INST-01: la contrasena va por fichero temporal 600, no por argv.
  # (credencial sintetica de prueba; el log serial es del entorno de test)
  printf 'umask 077; printf "%%s\\n" "%s" > /run/inst-pass && nexora-installer --auto /dev/vda --yes --user %s --password-file /run/inst-pass --profile office; rc=$?; rm -f /run/inst-pass; echo INSTALL-RC-$rc\n' "$PASS_NX" "$USER_NX"
  sleep 1800
  printf 'systemctl --failed --no-legend | wc -l; echo INSTALL-FAILED-MARK\n'
  sleep 5
  printf 'poweroff\n'
  sleep 30
} | timeout 2100 qemu-system-x86_64 "${QEMU_ARGS[@]}" \
    -drive "file=$ISO,media=cdrom,readonly=on" \
    -serial stdio 2>&1 | tee "$LOG" || true

if ! grep -q "Instalacion de NexoraOS completada" "$LOG"; then
  echo "[install-test] FALLO: el instalador no termino (ver $LOG)." >&2
  exit 1
fi
install_rc=$(grep -oE 'INSTALL-RC-[0-9]+' "$LOG" | head -1 | cut -d- -f3)
if [[ ${install_rc:-1} != 0 ]]; then
  echo "[install-test] FALLO: el instalador termino con codigo ${install_rc:-desconocido} (ver $LOG)." >&2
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
  # unidades fallidas: el numero forma parte del resultado (NX-QA-01)
  printf 'n=$(systemctl --failed --no-legend | wc -l); echo FIRSTBOOT-FAILED-$n\n'
  sleep 10
  printf 'nexora health >/dev/null 2>&1; echo HEALTH-RC-$?\n'
  sleep 10
  # NX-QA-02: 'free -m' produce 'Mem:'; se extrae la columna de uso
  printf 'u=$(free -m | grep Mem: | tr -s " " | cut -d " " -f3); echo RAM-USED-$u\n'
  sleep 10
  printf 'ping -c1 -W5 geo.mirror.pkgbuild.com >/dev/null && echo NET-OK || echo NET-FAIL\n'
  sleep 10
  printf 'echo "%s" | sudo -S pacman -Sy --noconfirm >/dev/null 2>&1 && echo PKG-OK || echo PKG-FAIL\n' "$PASS_NX"
  sleep 60
  printf 'poweroff\n'
  sleep 30
} | timeout 900 qemu-system-x86_64 "${QEMU_ARGS[@]}" \
    -serial stdio 2>&1 | tee "$BOOTLOG" || true

echo "[install-test] fase 3/3: verificacion"
fail=0
  printf 'n=$(systemctl --failed --no-legend | wc -l); echo FIRSTBOOT-FAILED-$n\n'
if [[ -z $failed_n ]]; then
  echo "  FALLO: sin login en el sistema instalado"; fail=1
elif (( failed_n != 0 )); then
  echo "  FALLO: $failed_n unidades systemd fallidas en el primer arranque"; fail=1
fi
grep -q 'HEALTH-RC-0' "$BOOTLOG" || { echo "  FALLO: nexora health devolvio error o no respondio"; fail=1; }
ram_used=$(grep -oE 'RAM-USED-[0-9]+' "$BOOTLOG" | head -1 | cut -d- -f3)
if [[ -z $ram_used ]]; then
  echo "  FALLO: no se pudo medir la RAM en reposo"; fail=1
elif (( ram_used > RAM_BUDGET_MB )); then
  echo "  FALLO: RAM en reposo ${ram_used} MB supera el presupuesto de ${RAM_BUDGET_MB} MB"; fail=1
else
  echo "  RAM en reposo: ${ram_used} MB (presupuesto ${RAM_BUDGET_MB} MB)"
fi
grep -q NET-OK "$BOOTLOG" || { echo "  FALLO: sin conectividad de red"; fail=1; }
grep -q PKG-OK "$BOOTLOG" || { echo "  FALLO: pacman/gestion de paquetes"; fail=1; }
if (( fail == 0 )); then
  echo "[install-test] OK: instalacion, primer arranque, unidades, health, RAM, red y paquetes verificados."
fi
exit $fail
