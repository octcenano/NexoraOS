# Nexora Guardian — suite de seguridad nativa

Documento de diseno y operacion de la suite de seguridad propia de NexoraOS.
Resumen ejecutivo en `system/security/README.md`; este documento amplía
arquitectura, respuesta coordinada, integraciones, recursos y validacion.

## 1. Objetivo

Cuatro motores especializados coordinados por Guardian Core:

| Motor | Inspiracion | Implementacion propia |
|---|---|---|
| Sentinel (deteccion local) | capacidades de correlacion tipo Sentinel | `nexora-sentinel` existente + bus Guardian |
| Crowd | CrowdSec | `nexora-crowd` (escenarios, reputacion, feeds opcionales) |
| Failguard | Fail2ban | `nexora-failguard` (logtail propio, filtros .nrule) |
| NetShield | Suricata | `nexora-netshield` (pcap/AF_PACKET, reglas propias) |

No se instalan ni dependen de esos proyectos; se reproducen las
funcionalidades esenciales con codigo original (Python stdlib). Donde hay
importadores de formatos ajenos, se declaran PARCIALES con sus limitaciones
(`system/security/rules/README.md`).

## 2. Flujo de datos (un solo evaluador)

```
nexora-sentinel ─┐
nexora-failguard ├─> events.jsonl (bus) ─> Guardian Core (unico evaluador)
nexora-crowd ────┤                            │ dedup + riesgo + correlacion
nexora-netshield ┘                            ▼
                                    decisions.jsonl + nftables (TTL)
```

- Los motores publican eventos con el esquema comun y NO evaluan respuestas
  globales; Failguard si aplica su restriccion propia (umbral de su filtro)
  porque es su funcion esencial, pero registra en el mismo journal de
  decisiones y respeta caducidad/reversion.
- Guardian Core consume el bus por cursor de bytes: cada evento se procesa
  una sola vez por el coordinador (sin reprocesado entre motores).

## 3. Esquema de evento

```json
{"id": "sha256-24", "ts": 1760000000.0, "source": "failguard",
 "kind": "auth_failure", "severity": "medium",
 "subject": {"ip": "203.0.113.9", "user": "admin"},
 "summary": "...", "raw": "...", "meta": {}}
```

`id` deriva de motor+tipo+sujeto: repeticiones comparten id y suben el contador
de ocurrencias (riesgo con tope) en lugar de duplicar eventos.

## 4. Riesgo y respuesta coordinada

- Base por severidad (info 5 ... critical 85), +10 por repeticion (tope 30),
  +20 si hay correlacion entre motores, intel externa con tope 25.
- Niveles: 1 observacion, 2 alerta, 3 correlacion/evaluacion, 4 solicitud de
  confirmacion, 5 restriccion temporal, 6 reversion automatica.
- Restriccion (nivel 5) exige: evidencia local, score >= 60 y >= 3
  ocurrencias. La intel externa aislada nunca llega a nivel 5.
- Si el sujeto ya esta restringido, la nueva deteccion pasa a nivel 4
  (confirmacion humana) en lugar de re-bloquear: proteccion antifalsos-positivos.
- Toda restriccion: TTL (900 s por defecto), set nftables con `timeout`
  nativo (caduca en el kernel aunque el daemon muera), registro completo en
  `decisions.jsonl` y reversion registrada como nivel 6 (`expire`).

## 5. Integracion nativa

- **Nexora Core / NKE**: `nexora-nke status` muestra el estado de la suite y
  `nexora-nke mode <m>` ajusta el perfil de Guardian (`nexora-guardian-core
  mode <m>`), que a su vez escribe `mode.json` consumido por la suite.
- **Watchdog**: `nexora-watchdog` supervisa y reinicia `nexora-guardian-core`.
- **NetWall**: complementario (netwall = veto por aplicacion con cgroups;
  Guardian = restriccion temporal por IP con nftables). Ambos usan nftables
  sin solaparse (tablas separadas).
- **Modos**: game (intervalo 30 s, correlacion OFF, bajo consumo), office y
  forge (15 s, correlacion ON), hacking y stealth (10 s, inspeccion completa).
  Ningun modo desactiva Failguard ni la evaluacion del bus.
- **Desktop/panel**: `nexora-guardian-core status` emite JSON utilizable por
  el panel; la API local (socket Unix `guardian.sock`) expone
  status/decisions/restrictions/cycle/expire/confirm.
- **Logs del sistema**: Failguard lee ficheros o `journal:<unidad>`.
- **Actualizaciones**: reglas en `/usr/lib/nexora/security/rules/*.nrule`;
  el administrador anade reglas en `/etc/nexora/guardian/rules/` (mismo
  formato; pase las rutas con `rules_paths`).

## 6. Adaptacion al hardware (bajo consumo)

- Clasificacion real por `/proc/meminfo`: < 4 GB light, < 16 GB balanced,
  resto extended. Intervalos 30/15/10 s; ventana de correlacion 120/300/600 s.
- Lectura incremental en todos los consumos (cursor de bytes del bus, offsets
  de logs); sin escaneos completos repetidos.
- Equipos modestos: perfil light + modo game/office; Failguard y evaluacion
  del bus permanecen activos (proteccion esencial nunca desactivada).
- `nexora-guardian-core metrics` muestra SOLO valores medidos (RSS de
  /proc/self/status, ticks de CPU de /proc/self/stat, contadores de eventos).
  No hay metricas simuladas.

## 7. Crowd: inteligencia con consentimiento y antimanipulacion

- Fuentes externas OPCIONALES: solo https de hosts autorizados explicitamente,
  tope 5 MB y 50.000 entradas, verificacion sha256 opcional, TTL de cache 24 h.
- IP privadas/loopback nunca se aceptan como indicadores maliciosos (evita
  bloqueos provocados por feeds manipulados).
- La intel externa informA (nivel <= 4); no bloquea sola.
- Intercambio saliente solo con `nexora-crowd consent on`; la exportacion es
  anonimizada (indicador + puntuacion).
- Sin conexion todo funciona con la cache local (decae, caduca).

## 8. NetShield: inspeccion pasiva

- Lector pcap propio segun la especificacion publica del formato (magics
  micro/nanosegundo, ambos endiannesses, LINKTYPE Ethernet) + decodificador
  Ethernet/VLAN/IPv4/IPv6/TCP/UDP.
- Reglas propias (`netshield`) por puertos y contenido (literal o hex) +
  anomalias: escaneo SYN de puertos y barrido de hosts.
- Captura en vivo AF_PACKET en modo pasivo (solo lectura); sin funciones
  ofensivas ni interceptacion activa. Sin privilegios, el modo habitual es
  analizar capturas (`analyze`).

## 9. Validacion

`tests/test_guardian.py` (65 pruebas, `python -m unittest`):

- Cada motor por separado: eventos, failguard (incremental, ventanas,
  confianza, caducidad), crowd (reputacion, feeds, consentimiento), netshield
  (pcap sintetico, reglas, escaneos).
- Correlacion entre motores (port_scan + auth_failure del mismo sujeto).
- Falsos positivos: umbral no alcanzado, listas de confianza, no re-bloqueo,
  intel externa sin bloqueo.
- Caducidad y reversion de restricciones (nivel 6) en Failguard y Core.
- Reglas: validador, reglas integradas, importadores parciales y una regla
  importada ejecutandose en el motor.
- CLI: humo de los cuatro binarios con estado aislado.

Limitaciones de laboratorio: la ISO/QEMU valida arranque y unidades; la
captura en vivo y nftables con privilegios se validan en hardware real.
