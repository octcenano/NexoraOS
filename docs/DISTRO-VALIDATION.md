# Validación de la distribución — NexoraOS

Pruebas reproducibles del ciclo de vida de la distribución. Estado medido frente a estado pendiente se declara explícitamente en cada sección: nada aquí se da por hecho sin ejecución.

## 1. Construcción de la ISO

```bash
sudo ./scripts/build-iso.sh          # tests + wheel + mkarchiso (perfil canonico system/archiso)
# o por fases:
cd system && bash archiso/build.sh assemble && bash archiso/build.sh iso
```

- **Automatizada**: workflow `ISO NexoraOS` (push a `main`, `system/**`) — VERDE de forma continua en CI; produce el artefacto `nexoraos-iso` con `.iso` + `.sha256`.
- **Verificado en este entorno de desarrollo**: el ensamblado del perfil (releng + paquetes + tools + wheel + escritorio) se ejecutó de extremo a extremo con un releng simulado; `mkarchiso` no puede ejecutarse sin contenedor privilegiado y red, por lo que la imagen final se verifica en CI.

## 2. Arranque UEFI y BIOS en QEMU

```bash
./scripts/test-iso-boot.sh system/out/nexoraos-*.iso uefi 600
./scripts/test-iso-boot.sh system/out/nexoraos-*.iso bios 600
```

Requisitos: `qemu-system-x86_64` + OVMF (para UEFI). La ISO lleva `console=ttyS0,115200` y autologin root por serial, por lo que la prueba es headless y evalúa el log serial (cargador → initramfs → live con prompt). **Automatizada** en el workflow `Distro Test NexoraOS` (bajo demanda). **Pendiente de primera ejecución**: no se ha corrido aún; el arranque en hardware real tampoco.

## 3. Instalación completa desatendida

```bash
./scripts/test-install-qemu.sh system/out/nexoraos-*.iso 8 bios
```

Crea un disco virtual, arranca la ISO y ejecuta en el live:
`nexora-installer --auto /dev/vda --yes --user nexora --password ... --profile office`.
Verifica que el instalador termina ("Instalacion de NexoraOS completada"). En TCG tarda 20-40 min. **Automatizada** en `Distro Test NexoraOS`. **Pendiente de primera ejecución.**

## 4. Primer arranque del sistema instalado

El mismo script rearranca desde el disco instalado y comprueba por consola serial: login del usuario creado, `systemctl --failed`, `nexora health`, conectividad (`ping`), gestión de paquetes (`sudo pacman -Sy`) y RAM en reposo (`free -m`). **Pendiente de primera ejecución.**

## 5. Conectividad y gestión de paquetes

Cubiertas por el paso 4 (NetworkManager habilitado por el instalador; DHCP en QEMU; `pacman` con keyring inicializado por pacstrap). En sistemas ya instalados: `nexora-privacy status` y `nexora-netwall show` permiten inspeccionar la capa de red sin alterarla.

## 6. Actualización y recuperación (A/B)

Dentro del sistema instalado:

```bash
nexora-core status      # ranura activa y arranques
nexora-core update      # snapshot a @root-b + pacman -Syu en la ranura inactiva
# reiniciar: la ranura pendiente se activa con nexora-core activate (nexora-core.service)
# si la actualizacion falla: entrada GRUB "NexoraOS (respaldo @root-b)" + nexora-core rollback
```

La instantánea `@root-b` se crea idéntica en la instalación, de modo que el rollback es válido desde el primer arranque. **Pendiente de validación E2E en QEMU** (depende del paso 3).

## 7. Componentes principales (host o sistema instalado)

```bash
nexora-perf status && sudo nexora-perf office    # perfiles (reversible: volver a aplicar otro)
nexora-nke status                                # nucleo adaptativo
nexora-watchdog once                             # supervision (timer en el sistema instalado)
nexora-ramopt status                             # politica de memoria
nexora-session status                            # sesion/Aura
nexora-doctor                                    # autodiagnostico
nexora-desktop --json                            # modelo de Nexora Desktop
```

## Limitaciones actuales (honestas)

- El arranque y la instalación E2E están **automatizados pero aún sin primera ejecución**: el resultado real se conoce al lanzar `Distro Test NexoraOS` o al probar en hardware.
- Los modos Gaming/Hacking/Office/Stealth/Forge existen como políticas del núcleo adaptativo (verificados por tests unitarios); los agentes específicos de cada modo siguen en estado declarado *stub*.
- La integración con Ollama está implementada contra loopback y probada con mocks; no probada contra un Ollama real.
- El consumo de RAM en reposo se **mide** en el paso 4 (`free -m`) pero no hay todavía una cifra publicada.
- Los binarios Rust de Nexora Desktop (`nexora-sessiond`, `nexora-panel`) solo entran en la ISO si se precompilan en `system/desktop-rs/bin/` (CI los construye como artefacto; compilación en el contenedor de ISO pendiente).
