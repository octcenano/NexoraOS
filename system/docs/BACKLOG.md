# NEXORA OS - Master list de ideas y funcionalidades pendientes

Inventario de ideas pendientes. Reglas: no marcar como completado sin codigo
real verificado; toda implementacion incluye tests, revision de bugs, seguridad,
UX/UI, watchdogs y daemons; compatibilidad con el nucleo adaptativo; sin modulos
aislados.

Estado 0.3.0: RAM < 500 MB (ramopt) y modo sigilo Tor con niveles Lite /
Balanced / Advanced / Isolated implementados. CI en GitHub Actions con
validacion y construccion de ISO funcional (archiso). El resto queda pendiente
y se gestiona por fases (seccion 16).

## 1. Nucleo adaptativo y Nexora Kernel Engine
- Parcial: aplicacion real de politicas de CPU (perfiles + hwprofile + NKE)
- Parcial: gestion dinamica de RAM (nexora-ramopt + decision de NKE)
- [ ] Asignacion inteligente de recursos segun tareas
- [ ] Monitorizacion de GPU y VRAM
- [x] Monitorizacion de bateria (metricas de nexora-nke)
- Parcial: cgroups reales (limites systemd por daemon; por app via Cell/NetWall)
- Parcial: programas eBPF propios (sondas en ebpf/)
- [x] Coordinacion Core/Engine/Guardian/Adapt (nexora-nke)
- [x] Adaptacion automatica por hardware, temperatura y carga (bucle NKE)
- [ ] Prioridades inteligentes de procesos (pendiente: ionice/nice adaptativos)
- [x] Recuperacion automatica si una optimizacion empeora el rendimiento (NKE)
- [ ] Deteccion de cuellos de botella
- [ ] Optimizacion dinamica completa sin cambio manual de perfil

## 2. Sentinel
- [x] Sentinel AV: antivirus defensivo (nexora-antivirus)
- [x] Analisis automatico de descargas
- [ ] Deteccion con firmas YARA (actualmente regex propias + hashes)
- [x] Analisis de comportamiento sospechoso (nexora-sentinel + eBPF)
- [ ] Deteccion de persistencia de malware
- [x] Deteccion de escaladas de privilegios
- [ ] Monitorizacion de procesos en tiempo real continua
- [x] Integracion con eBPF
- [x] Cuarentena
- [x] Historial de amenazas (events.jsonl)
- [x] Consola de eventos, auditoria y cuarentena con respuestas autorizadas (nexora-av-console)
- [x] Integracion con NetWall (contain: STOP + veto de red)
- [x] Watchdogs especializados (nexora-watchdog + WatchdogSec de nexora-nke)
- [ ] Integracion con Guardian
- [ ] Recuperacion automatica ante incidentes
- [ ] Proteccion en tiempo real configurable
- [ ] Panel de seguridad en Nexora Desktop

## 3. Gaming Engine
- Parcial: perfil game en nexora-perf / nexora-hwprofile (sysctl, scx_lavd).
- Todo lo demas pendiente: deteccion de juegos, perfiles por juego, NGNE,
  latencia, DNS adaptativo, prioridades de red, monitor de rendimiento,
  integracion Steam y NKE.

## 4. Stealth - privacidad y aislamiento
- [x] Modo Stealth con niveles Lite / Balanced / Advanced / Isolated
- [x] Tor Manager (nexora-tor, torrc.nexora, unidad systemd)
- [ ] Integracion con Tor Browser
- [ ] Aislamiento de sesiones (parcial via Cell)
- [ ] Perfiles de privacidad
- [ ] Centro de privacidad
- [ ] Monitor de conexiones
- [x] Proteccion contra filtraciones DNS (DNSPort 5353 + kill-switch)
- [ ] Gestion de metadatos
- [ ] Sandbox para aplicaciones (existente: Cell; pendiente integracion Stealth)
- [ ] Gestion de VPN
- [ ] Auditoria de privacidad
- [ ] Gestion configurable de datos y sesiones

## 5. Forge - desarrollo
- Todo pendiente: entornos por proyecto, herramientas bajo demanda, gestor de
  compilaciones, integracion NKE.

## 6. Office / Study
- Parcial: perfil office (swappiness 180, scx_bpfland, bajo consumo).
- Pendiente: instalacion/configuracion LibreOffice, integracion Obsidian,
  gestor de documentos, tareas adaptativas, swap adaptativo, NKE.

## 7. Hacking / Cybersecurity
- Todo pendiente: laboratorios aislados, auditoria, analisis de redes
  autorizadas, informes, niveles de herramientas, registro de operaciones.

## 8. Multimedia
- Todo pendiente: reproductor propio, biblioteca, listas, controles globales.

## 9. Nexora Desktop
- Parcial: Nexora Session (Aura, audio y sonidos, notificaciones, integracion
  con XFCE, preferencias, huella audiovisual con chime propio).
- Iniciado (Fase 1 de sustitucion progresiva): desktop-rs en Rust, con
  nexora-sessiond (daemon std puro, socket Unix PING/STATUS/GET/SET, pruebas
  unitarias en CI) y nexora-panel (barra GTK3 en Rust). La reescritura
  completa de XFCE en Rust sigue por fases: nada se declara sustituido
  mientras el componente original siga activo.
- Todo lo demas pendiente: validacion GTK3, refinamiento XFCE, polkit, centros de
  actualizaciones y aplicaciones, integraciones visuales, monitorizacion,
  notificaciones inteligentes, accesibilidad, revision UX/UI, recuperacion de sesion.

## 10. Red y conectividad
- [x] NetWall (parcial: cgroups + nftables + mapa eBPF)
- Pendiente: DNS inteligente, perfiles por app, VPN, monitor de trafico,
  diagnostico y recuperacion automatica, NGNE, validacion en hardware real.

## 11. IA y agentes
- Parcial: Guardian con punto de enganche llama.cpp; coordinacion de agentes
  via nexora-nke (P1).
- Pendiente: Model Manager, seleccion automatica, requisitos RAM/VRAM,
  centros de agentes y modelos.

## 12. Watchdogs, daemons y mantenimiento
- Parcial: nexora-doctor (5 comprobaciones + --auto), timers nexora-doctor y
  nexora-lens, limites MemoryMax en daemons, nexora-watchdog (supervision y
  reinicio de nke, sentinel, tor y ramopt), nexora-nke como daemon residente
  con WatchdogSec y recuperacion automatica, nexora-supervisor (Sentinel
  Supervisor: bloqueos, huerfanos, recuperacion controlada, mantenimiento).
- Pendiente: validacion en hardware real, prevencion de bucles de reinicio.

## 13. Distribucion e instalador
- [x] ISO reproducible construida por CI (archiso + GitHub Actions, job iso)
- [x] Instalador exclusivo nexora-installer (sustituye a archinstall, que no
      esta en la ISO): menus guiados, resumen y confirmacion, GPT (ESP o BIOS
      boot), A/B en btrfs con @root-b identica desde el inicio, GRUB con
      respaldo, perfiles NexoraOS y sigilo Tor al terminar, es_ES + teclado es,
      --auto --yes para QEMU, registro en /var/log
- [x] ISO ligera: lista de paquetes propia y minima (17) en lugar del releng
      completo (~130 paquetes)
- Parcial: imagen de recuperacion (recovery/), PKGBUILD del kernel
- Pendiente: arranque validado en QEMU y hardware fisico, instalador grafico,
  systemd-boot, recuperacion ante instalaciones fallidas, primer arranque,
  ARM64, tablets, firmware

## 14. Calidad, seguridad y testing
- Todo pendiente. Objetivos: >= 1500 pruebas por modo; >= 200 por
  funcionalidad nueva o modificada; unitarias, integracion, regresion,
  seguridad y rendimiento; prohibidos tests simulados como sustituto de
  validaciones reales y continue-on-error / || true para ocultar fallos.

## 18. Guardian suite (seguridad nativa, P2)
- [x] Bus de eventos comun con esquema propio y consumo por cursor (un solo
      evaluador: nexora-guardian-core; sin reprocesado entre motores)
- [x] Puntuacion de riesgo con tope de intel externa (una alerta externa
      aislada jamas provoca restriccion)
- [x] Correlacion entre motores por sujeto (reglas .nrule tipo correlation)
- [x] Niveles de respuesta 1-6 con registro de decisiones, confirmacion
      humana (nivel 4), restriccion temporal con TTL nftables y reversion
      automatica (nivel 6); sin nft/root se registra enforced: false
- [x] nexora-crowd: escenarios, reputacion con decaimiento, fuentes externas
      opcionales (solo https autorizado, tope de tamano, sha256 opcional),
      consentimiento explicito, funcionamiento sin conexion, indicadores
      privados/loopback rechazados
- [x] nexora-failguard: lectura incremental con offsets, filtros .nrule,
      ventanas deslizantes, listas de confianza, caducidad y reversion
- [x] nexora-netshield: lector pcap propio, decodificador
      Ethernet/VLAN/IPv4/IPv6/TCP/UDP, reglas propias, anomalias (escaneo
      SYN, barrido), inspeccion estrictamente pasiva
- [x] Perfiles por hardware real (light/balanced/extended) y modos
      game/office/forge/hacking/stealth sin desactivar protecciones
      esenciales; metricas solo con valores medidos
- [x] Importadores PARCIALES de fail2ban, Suricata y CrowdSec con
      limitaciones documentadas (security/rules/README.md, docs/GUARDIAN.md)
- [x] Unidades systemd (guardian-core, failguard, crowd, netshield),
      integracion con nexora-nke (status/mode), nexora-watchdog, nexora-doctor
      e instalador/ISO; 65 pruebas en tests/test_guardian.py
- [ ] Panel grafico de Guardian en Nexora Desktop (hoy: status JSON + API socket)
- [ ] Validacion en hardware real (captura AF_PACKET en vivo, nftables con
      privilegios, consumo medido en equipo modesto)
- [ ] Compatibilidad ampliada de importadores (pcre, grupos de puertos,
      leaky buckets completos de CrowdSec)

## 15-17. Reglas, orden e informe
Reglas obligatorias por implementacion, fases de desarrollo y plantilla de
informe por ZIP: ver README.md y los criterios fijados en la hoja de ruta.
