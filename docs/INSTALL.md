# Guía de instalación — NexoraOS

## Distribución instalable (recomendado)

1. Obtén la ISO (CI "ISO NexoraOS" en cada push a `main`, artefacto `nexoraos-iso`, o constrúyela tú: `sudo ./scripts/build-iso.sh`).
2. Arranca la ISO (UEFI o BIOS; la ISO lleva consola serial `ttyS0,115200` con autologin root para instalación headless).
3. Ejecuta `nexora-installer` (interactivo, con menús y resumen) o en modo desatendido:

```bash
nexora-installer --auto /dev/vda --yes \
  --user nexora --password CONTRASENA \
  --hostname nexora --tz Europe/Madrid \
  --profile office            # game | ai | office | battery | meteo
  # opcional: --stealth lite|balanced|advanced|isolated
```

Qué hace el instalador:

- GPT + Btrfs con ranuras A/B: `@root-a` (activa), `@root-b` (instantánea idéntica de respaldo desde el primer arranque) y `@home`.
- Sistema base + escritorio (XFCE + capa Nexora + LightDM) + herramientas NexoraOS + CLI Python `nexora` (wheel incluido en la ISO).
- Usuario administrador (grupo `wheel` + sudo). `root` permanece bloqueado; la administración es por sudo.
- zram (zstd, hasta la mitad de la RAM) vía `zram-generator`.
- GRUB con entrada de respaldo `@root-b` (recuperación ante actualización defectuosa).
- Servicios habilitados (conjunto mínimo, sin duplicados): NetworkManager, LightDM, `nexora-core.service` (activación A/B pendiente), `nexora-nke.service` (núcleo adaptativo), `nexora-ramopt.service` + timer, `nexora-watchdog.timer` y `serial-getty@ttyS0` para consola serie.
- Registro completo en `/var/log/nexora-installer.log`.

### Recuperación ante instalaciones fallidas

Si el instalador aborta (pacstrap sin red, disco no válido, etc.), imprime las últimas líneas del registro y desmonta `/mnt`; el disco puede quedar particionado pero **sin arranque activo**. Reejecutar `nexora-installer` reinicia desde cero (limpieza de firmas con `wipefs` y reparticioneado). Para revertir una **actualización** defectuosa del sistema ya instalado: elige la entrada GRUB `NexoraOS (respaldo @root-b)` y usa `nexora-core update|rollback|status`.

## Desde el paquete (Arch Linux existente)

```bash
git clone https://github.com/octcenano/NexoraOS
cd NexoraOS/packaging/arch
makepkg -si          # CLI nexora + escritorio (tag v0.9.0)
```

Para solo las herramientas del sistema (bash), hay un segundo paquete:

```bash
cd NexoraOS/system/packaging && makepkg -si   # nexoraos-tools
```

## Desde el código

```bash
git clone https://github.com/octcenano/NexoraOS && cd NexoraOS
python -m pip install .
nexora --help
nexora health
```

## Desinstalación

```bash
sudo pacman -R nexora-os        # o nexoraos-tools
rm -rf ~/.config/nexora ~/.local/state/nexora
```

## Validación de la distribución

Las pruebas reproducibles (construcción de ISO, arranque UEFI/BIOS en QEMU, instalación desatendida y primer arranque) están documentadas en `docs/DISTRO-VALIDATION.md` y automatizadas en el workflow `Distro Test NexoraOS` (bajo demanda) y en `scripts/test-iso-boot.sh` / `scripts/test-install-qemu.sh`.
