# Changelog

## Correccion de errores funcionales (rama `vibe/estabilizacion-distro`)

### Corregido

- `nexora-core update` no funcionaba desde la ranura A (caso normal tras instalar): la seleccion de ranura usaba un `[[ ]] &&` que abortaba con `set -e` cuando la condicion era falsa. Ademas, el snapshot usaba rutas `/@root-x` que no existen desde un sistema arrancado con `rootflags=subvol=@root-a`; ahora monta el top-level btrfs (`subvolid=5`) para crear la ranura y ejecuta `pacman -Syu` dentro de la ranura nueva.
- `nexora-core activate` concilia ahora la ranura activa con la realmente arrancada (`rootflags=subvol=@root-*` en `/proc/cmdline`): arrancar la entrada de respaldo `@root-b` promueve esa ranura; ya no marca como activa una ranura que no se esta ejecutando.
- Instalador: `GRUB_DEFAULT=saved` + `GRUB_SAVEDEFAULT=true`, de modo que arrancar una vez la ranura de respaldo la convierte en predeterminada (cambio de ranura persistente).
- `nexora-hwprofile`: si `/etc/nexora/hwprofile.conf` no existe (lo normal), el `[[ -f ]] && source` abortaba el script con `set -e`; `nexora-perf <perfil>` fallaba siempre. Ahora el fichero opcional solo se carga si existe.
- `nexora-cell`: el bucle de busqueda de manifiesto abortaba cuando no habia manifiesto (caso normal); ahora solo se ejecuta con manifiesto o con los valores por defecto.
- `nexora-stealth.service` usaba `%I` sin ser plantilla (la instancia quedaba vacia y el oneshot fallaba): convertida en plantilla `nexora-stealth@.service`; el instalador habilita `nexora-stealth@<nivel>` cuando se elige sigilo.
- `nexora-doctor.timer` referenciaba un servicio inexistente: anadido `nexora-doctor.service` (oneshot, con `SuccessExitStatus=1` porque el exit 1 significa "incidencias informadas", no fallo de la unidad).
- Pruebas QEMU: instalacion de `qemu-utils` (`qemu-img`) en el workflow; esperas de arranque ampliadas para TCG (1-3 min en live, 90 s antes del login en el sistema instalado).

## Estabilizacion de distribucion (rama `vibe/estabilizacion-distro`)

### Corregido (instalacion, critico)

- `nexora-installer`: el modo `--auto --yes` ya es desatendido de verdad: contrasena obligatoria via `--password` (antes caia en un `passwd` interactivo que bloqueaba la instalacion).
- `nexora-installer`: `sudo` estaba ausente de la lista de paquetes aunque se creaba `/etc/sudoers.d/wheel`; anadido. Anadidos tambien `zram-generator` (+ `/etc/systemd/zram-generator.conf`) en lugar de habilitar a ciegas `systemd-zram-setup@zram0` (unidad que no existia y abortaba el instalador por `set -e`).
- `nexora-installer`: layout normalizado. Antes copiaba el arbol del repo y las rutas de unidades (`tools/sentinel/...`) y los enlaces (`tools/*/nexora-*`) no coincidian: los `cp` fallaban y el instalador moria tras pacstrap. Ahora `system/` es la fuente canonica (`/usr/lib/nexora/tools/<componente>/`) con enlaces de compatibilidad `/usr/lib/nexora/<componente>` y CLI en `/usr/local/bin`.
- `nexora-installer`: instalacion real de la CLI Python `nexora` en el destino (wheel incluido en la ISO; antes no se instalaba).
- GRUB: entrada de respaldo `@root-b` corregida (antes apuntaba a `/boot/vmlinuz-linux` dentro de btrfs sin prefijo de subvolumen: no arrancaba). Ahora resuelve por modo: UEFI busca el ESP (kernel compartido) y BIOS usa `/@root-b/boot/...`; microcode incluido.
- Recuperacion: trap de salida que imprime las ultimas lineas del registro y desmonta `/mnt` ante cualquier fallo; limpieza de firmas previas del disco (`wipefs`); habilitacion tolerante de unidades (una unidad ausente ya no aborta la instalacion).
- Escritorio: el instalador instala XFCE + LightDM + capa Nexora (tema, autostart) y habilita LightDM; `nexora-core.service` (activacion A/B) ahora se copia y habilita (antes su unidad apuntaba a `/usr/bin/nexora-core`, ruta inexistente, y no se copiaba).
- Consola serial: la ISO lleva `console=ttyS0,115200` y autologin root por serial (instalacion y pruebas headless).

### Corregido (integracion y duplicados)

- Un solo perfil ISO y un solo pipeline: retirado el perfil legacy `packaging/archiso` (con el instalador antiguo `install-nexora.sh` ya retirado y version 0.4.0); `scripts/build-iso.sh` usa el perfil canonico; el job `iso-build` de CI valida la fuente y `iso.yml` construye la ISO.
- Unidades systemd: `nexora-core.service` corregido; retirada `nexora-watchdog.user.service` (duplicada del watchdog del sistema); PKGBUILD `nexoraos-tools` actualizado (0.9.0): incluye NKE/watchdog/session, instala todas las unidades y crea enlaces en `/usr/bin`.
- Version de la ISO sincronizada con `nexora/__init__.py` (0.9.0-beta) y `install_dir=nexora`.

### Anadido

- Pruebas reproducibles de distribucion: `scripts/test-iso-boot.sh` (arranque UEFI/BIOS en QEMU) y `scripts/test-install-qemu.sh` (instalacion desatendida completa + primer arranque + red + paquetes + RAM), workflow `Distro Test NexoraOS` (bajo demanda) y `docs/DISTRO-VALIDATION.md`.
- Autostart de Nexora Desktop Rust (`nexora-sessiond`, `nexora-panel`) con TryExec, de modo que solo se activan si los binarios estan presentes.

## Beta 0.9.0 (2026-11-28)

### Resumen

Version beta coherente: ISO construida en CI, instalador propio, herramientas del sistema completas y Nexora Desktop Fase 1 en Rust. La fuente de version es `nexora/__init__.py` (`0.9.0-beta`), replicada en `defaults.json` y `PKGBUILD`. Como publicar: `docs/RELEASE.md`.

### Añadido en este ciclo (0.5 a 0.9)

- Instalador exclusivo `nexora-installer` (interactivo y `--auto`, menus, perfiles, sigilo, resumen; sustituye a archinstall): A/B en btrfs con `@root-b` identica desde el inicio, GRUB con respaldo, es_ES, registro en `/var/log`, y ISO con lista propia minima de 17 paquetes.
- `nexora-nke` (nucleo adaptativo: unifica Sentinel/Guardian/Core, 5 modos, recuperacion automatica) y `nexora-watchdog` (supervision y reinicio de daemons); el instalador habilita NKE y watchdog.
- P1 ampliacion: `nexora-av-console` (eventos, auditoria, cuarentena autorizada, integracion NetWall), `nexora-supervisor` (salud: bloqueos, huerfanos, recuperacion controlada, mantenimiento) y `nexora-session` (Aura, audio, notificaciones, escritorio, preferencias, huella audiovisual con chime propio).
- Nexora Desktop Fase 1 en Rust: `nexora-sessiond` (demonio de sesion, std puro, con tests) y `nexora-panel` GTK3; CI de escritorio y integracion opcional en la ISO.

### Corregido

- NGNE: parser de ping con formato real (valores separados por barras); rutas de tc/pkexec/resolvectl inexistentes declaradas como no disponible; tests alineados con el contrato de restauracion verificada y fixture de `/proc/net/route` en little-endian.
- `nexora-ramopt`: la escritura en /etc ocurre solo en apply; status/report/trim no tocan nada sin root.
- `nexora-doctor`: binarios ausentes (pacman/systemctl) manejados con elegancia en hosts no Arch; sin traceback.
- `nexora-sessiond`: compilacion corregida (E0308 en el match de argumentos).
- Repositorio: `.gitignore` nuevo y `Cargo.lock` versionado.

## Correcciones de CI y calidad (2026-11-28)

### Corregido
- NGNE (`nexora/gaming/network`): el parser de ping leía el rtt como tokens separados por espacios, pero ping real imprime `min/avg/max/mdev` separado por barras; `avg_ms` y `jitter_ms` salían siempre vacíos. Ahora se parsea el formato real.
- NGNE: las rutas de `tc`, `pkexec` y `resolvectl` configuradas pero inexistentes se usaban igualmente y el fallo aparecía tarde (en el ejecutor). Ahora se resuelven con comprobación de existencia y el estado se declara `unavailable`.
- Tests de NGNE desalineados con el contrato real: fixture de gateway en big-endian (el kernel imprime `/proc/net/route` en little-endian: 192.168.1.1 → `0101A8C0`), helper `make_diag` que duplicaba `ping_path` al sobrescribirlo, índices de argv que no contaban la lectura previa de la cola, guion DNS que esperaba `revert` en lugar de la restauración verificada con los servidores previos, y motor sin guion para la lectura de `tc` en `diagnose`.
- `nexora-ramopt`: `status` y `report` ejecutaban `mkdir` en `/etc/systemd` al arrancar y fallaban sin root; la escritura ahora ocurre solo en `apply`.
- `nexora-sessiond`: el `match` sobre `&[String]` contra patrones `&str` no compilaba (E0308); convertido a `&str` antes del `match`.
- Repositorio: `.gitignore` nuevo para artefactos de build (`__pycache__`, `target/`, ISO, logs de CI) y `Cargo.lock` versionado para los binarios de `system/desktop-rs`.
## Guardian suite: seguridad nativa (Nexora Guardian, P2)

### Nueva suite en system/security/ (implementacion propia, sin codigo de terceros)
- Guardian Core (`nexora-guardian-core`): unico evaluador del bus de eventos
  comun (JSONL con cursor de bytes), deduplicacion por identidad, puntuacion
  de riesgo (tope de intel externa), correlacion entre motores por sujeto,
  niveles de respuesta 1-6 (observacion, alerta, correlacion, confirmacion,
  restriccion temporal, reversion), registro de decisiones con caducidad,
  perfiles por hardware real y API local por socket Unix.
- nexora-crowd: escenarios, reputacion con decaimiento, fuentes externas
  opcionales (solo https autorizado, tope 5 MB/50k entradas, sha256
  opcional), consentimiento explicito persistido, cache local que funciona
  sin conexion y rechazo de indicadores privados/loopback (antimanipulacion).
- nexora-failguard: lectura incremental de logs con offsets persistentes,
  filtros .nrule con regex, ventanas deslizantes, listas de confianza
  (IP/CIDR/usuario), restricciones temporales con caducidad y reversion.
- nexora-netshield: lector pcap propio (formato estandar, ambos endiannesses
  y resolucion micro/nanosegundo), decodificador Ethernet/VLAN/IPv4/IPv6/TCP/
  UDP, reglas propias y anomalias (escaneo SYN, barrido de hosts);
  inspeccion estrictamente pasiva (pcap o AF_PACKET de solo lectura).
- Formato de reglas propio .nrule (failguard/netshield/correlation/scenario)
  e importadores PARCIALES de fail2ban, Suricata y CrowdSec con limitaciones
  documentadas; nunca se afirma compatibilidad completa.
- Restricciones con sets nftables y `timeout` nativo (caducan en el kernel
  aunque el daemon muera); sin privilegios se registran como propuestas
  (`enforced: false`) y se declara honestamente.
- Integraciones: unidades systemd con endurecimiento, nexora-nke (status y
  ajuste de perfil por modo), nexora-watchdog y nexora-doctor (nueva unidad
  supervisada), instalador e ISO (unidades copiadas, guardian-core y
  failguard habilitados), Makefile y PKGBUILD.
- 65 pruebas nuevas en tests/test_guardian.py (motores por separado,
  correlacion, falsos positivos, caducidad/reversion, reglas e importadores,
  humo de los cuatro CLI).
- Documentacion: docs/GUARDIAN.md, security/README.md, security/rules/README.md.

## Beta 0.4.0: cierre de beta y procesos (2026-11-12)

### CI/CD
- CI verde con la suite ampliada: tests (257), lint (ShellCheck, bash -n, gitleaks), package (wheel) e iso-build (ISO real construida en el contenedor archlinux:base privilegiado; runs 40 a 42). Los runs posteriores al fix de meteorología quedaron en cola por saturación de runners del plan gratuito; el estado exacto por run se mantiene en docs/QA_REPORT.md.
- Corregida la última incidencia de tests: la expectativa de meteorología contenía doble codificación UTF-8 (CÃ³digo) y no coincidía con la salida correcta del proveedor (Código); corregido el test en 8643187 tras corregir el motor en e24b5c0.
- Diagnóstico de fallos legible: los tres jobs de CI publican un issue con los logs al fallar; iso-build lo hace vía API con curl porque gh no existe en el contenedor Arch. Los issues de diagnóstico generados durante la depuración están cerrados.
- Nuevo workflow de seguridad (`.github/workflows/security.yml`): bandit (análisis estático), pip-audit (vulnerabilidades en dependencias, semanal y en cada push) y gitleaks sobre el historial completo (secretos). Cada hallazgo se publica como issue. Los tres análisis están en verde (runs 10 y 11): sin hallazgos de bandit ni gitleaks y sin vulnerabilidades conocidas en dependencias, tras excluir el paquete local nexora-os del freeze (no está publicado en PyPI) y auditar el resto con --no-deps.
- Nuevo workflow de release (`.github/workflows/release.yml`): al crear un tag v* construye el wheel y la ISO, genera el sha256 y crea un release borrador con ambos. La publicación es manual: nadie publica una beta sin revisión.

### Nexora System Center (secciones completadas)
- Usuarios: listado real de cuentas desde /etc/passwd (solo lectura), separando cuentas humanas de las de sistema. La edición de cuentas queda fuera de la beta y lo declara.
- Actualizaciones: consulta real de paquetes pendientes con pacman -Qu (solo lectura, sin shell, con tiempo de espera).
- Acciones privilegiadas cerradas: la actualización del sistema se lanza exclusivamente vía pkexec con una lista blanca fija de argv (sin interpolación); la autenticación la decide polkit. La interfaz nunca construye comandos dinámicos ni toca contraseñas.
- Tests nuevos: passwd real y sintético, salida de pacman -Qu simulada con script fijo, catálogo de acciones privilegiadas, rechazo de acciones desconocidas y contexto deshabilitado, ausencia de pkexec declarada como unavailable.

## En desarrollo (Nexora Desktop, 2026-11-11)

### Nexora Desktop (nuevo)
- Nuevo paquete `nexora/desktop` con separación estricta modelo/vista: los modelos son Python puro, testables sin entorno gráfico; la vista GTK3 (`gtkui.py`) se importa de forma diferida y su ausencia produce un error claro, no un fallo silencioso.
- **Nexora Shell** (`shell.py`): índice real de aplicaciones instaladas (parseo de archivos .desktop de XDG), búsqueda global (aplicaciones + comandos Nexora fijos), diseño declarativo del panel con plugins reales de xfce4-panel, notificaciones vía notify-send sin shell y escritorios virtuales declarativos para xfwm4.
- **Nexora Dashboard** (`dashboard.py`): CPU, RAM y swap desde /proc/meminfo, GPU, temperaturas de hwmon, almacenamiento, interfaces de red, batería, procesos top por RSS real (/proc), estado de servicios con systemctl y actividad de Core/NKE. Cada sección declara su estado: ok, no_data, unavailable o error; ninguna cifra inventada.
- **Nexora Mode Center** (`mode_center.py`): activar, combinar y desactivar los cinco modos oficiales con intensidades 1/2/3/full; cambios previstos calculados con build_allocation (plan real, no decorativo); conflictos declarativos entre modos (stealth frente a gaming/forge); recuperación de la configuración anterior mediante instantánea reversible.
- **Nexora NKE Control** (`nke_control.py`): estado del motor, capacidades del kernel, eBPF con degradación declarada, catálogo de políticas con explicación, acciones supervisadas pendientes con aprobación/rechazo, deshacer, historial y huella propia del NKE (duración media y máxima de ciclo).
- **Nexora Hub** (`hub.py`): agentes (modos y especialistas) con estado real de ejecución, modelos IA por proveedor sondeando solo endpoints de loopback (Ollama, llama.cpp, LocalAI; OpenAI-compatible) y herramientas instaladas por categoría XDG.
- **Nexora System Center** (`system_center.py`): catorce secciones que reutilizan herramientas de XFCE y Linux con lista blanca de comandos fijos y ejecución sin shell.
- **Orquestador** (`app.py`): ciclo de vida start/shutdown con registro de eventos acotado, rechazo explícito de ejecución como root, modelo completo serializable para la GUI y arranque GTK diferido.
- **Vista GTK3** (`gtkui.py`): ventana con pestañas por módulo, tema oscuro por defecto, acento y CSS del tema Nexora-Dark si está instalado. No ejecutada aún en entorno gráfico (sin PyGObject en CI): probada la ausencia controlada.
- **API del NKE ampliada** (`engine.py`): `last_supervised()`, `approve_proposal()`, `reject_proposal()` y `undo_last()`.
- **Integración XFCE** (`packaging/xfce/`): sesión `nexora-session.sh` con recuperación, autostart, scripts xfconf de panel y apariencia, y tema GTK3 oscuro Nexora-Dark.
- **Empaquetado**: PKGBUILD con dependencias opcionales de escritorio; la ISO incluye la pila XFCE mínima.
- **CLI**: `nexora desktop --json` y `--gtk`; comando `nexora-desktop` como entry point del paquete.
- **Tests**: `tests/test_desktop.py` (índice y búsqueda, estados del dashboard, procesos reales, validación de servicios, mode center con plan y rollback, NKE control, hub con sondeo loopback, lista blanca, ciclo de vida y rechazo de root).

## En desarrollo (Fase 5: modos oficiales, 2026-11-11)

### Cinco modos oficiales con intensidades
- `nexora/core/registry.py`: los modos oficiales son gaming, hacking, office, stealth y forge, con intensidades 1, 2, 3 y full respaldadas por las LevelPolicy reales.
- Creator deja de estar registrado como modo. Meteorology y Security quedan como agentes especializados.
- CLI: `nexora mode <nombre> [--intensity 1|2|3|full]` y `nexora modes`.
- Configuración: `modes_enabled` actualizado en `config/defaults.json` y su copia empaquetada.
- Corregido `packaging/archiso/profiledef.sh`: `buildmodes=('iso')`.

## En desarrollo (Nexora Kernel Engine, 2026-11-11)

### NKE — Nexora Kernel Engine (nuevo)
- Motor de optimización en espacio de usuario sobre /proc, /sys, PSI, cgroups v2 y systemd.
- Detección real de capacidades; monitor adaptativo (2 s a 60 s); hallazgos por umbrales; políticas A/B/C con Safety Controller y rollback; cooldown y límites por ciclo; Kernel Manager y Module Manager de solo lectura.
- CLI `nexora nke` y `nexora-nke`; unidad systemd endurecida; tests y `docs/NKE.md`.

## 0.4.0-beta (2026-11-11)

### Watchdog, motor IA, Security, build y CI
- Watchdog: modo diagnóstico, historial, anti-bucle, unidades systemd endurecidas.
- Motor IA: list_models, has_model, select_model, detect_backends (solo loopback), errores como estado.
- Agente Security: inventario de sockets, antigüedad de sincronización de pacman, informe atómico 600.
- Build: scripts/build-iso.sh con verificación sha256 y El Torito; PKGBUILD 0.4.0.
- CI: gitleaks fijado a v8.21.2; ShellCheck vía apt; job de ISO en contenedor archlinux:base.

## 0.3.0-beta

- Rama de recuperación, endurecimiento del vault, permisos por herramienta, dashboard de modos, CLI ampliada, perfil archiso y PKGBUILD iniciales, workflow CI.

## 0.2.0-beta

- Prototipo inicial: CLI, agentes base y meteorología, core, diagnóstico de salud, dashboard de texto.
