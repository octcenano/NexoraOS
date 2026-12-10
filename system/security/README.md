# Nexora Guardian: suite de seguridad nativa de NexoraOS

Cuatro motores especializados + un coordinador. Implementaciones propias
(Python stdlib, sin dependencias externas), inspiradas en las capacidades de
Sentinel, CrowdSec, Fail2ban y Suricata, sin codigo de esos proyectos.

**Nota de nombre**: el componente `system/guardian/` (`nexora-guardian`) es el
agente LLM local, distinto de esta suite. La suite vive en `system/security/`
y sus binarios son `nexora-guardian-core`, `nexora-crowd`, `nexora-failguard`
y `nexora-netshield`.

## Componentes

| Motor | Binario | Funcion |
|---|---|---|
| Guardian Core | `nexora-guardian-core` | Coordinador: bus, riesgo, correlacion, niveles, API local |
| Sentinel (integracion) | `nexora-sentinel` (existente) | Deteccion conductual local; publica en el bus de Guardian |
| Crowd | `nexora-crowd` | Escenarios, reputacion, fuentes externas opcionales con consentimiento |
| Failguard | `nexora-failguard` | Logs incrementales, filtros, restricciones temporales reversibles |
| NetShield | `nexora-netshield` | Inspeccion pasiva de trafico (pcap/AF_PACKET), reglas y anomalias |

## Arquitectura clave

1. **Bus de eventos comun** (`guardianlib/events.py`): JSONL append-only en
   `/var/lib/nexora/guardian/events.jsonl` (fallback
   `~/.local/state/nexora/guardian`). Los motores solo publican; Guardian Core
   es el UNICO evaluador (consume por cursor de bytes), lo que evita que cuatro
   motores procesen los mismos eventos.
2. **Deduplicacion por identidad**: el id deriva de motor+tipo+sujeto; las
   repeticiones cuentan como ocurrencias (suben el riesgo con tope) en lugar
   de crear eventos nuevos.
3. **Riesgo** (`guardianlib/risk.py`): base por severidad + repeticiones +
   correlacion + intel externa con tope 25. La intel externa jamas provoca
   bloqueo por si sola (exige evidencia local y repeticion).
4. **Niveles de respuesta** (`guardianlib/decisions.py`): observacion (1),
   alerta (2), correlacion (3), confirmacion (4), restriccion temporal (5),
   reversion (6). Toda restriccion tiene TTL, se aplica con sets nftables con
   `timeout` nativo (caduca aunque el proceso muera) y se registra; sin
   privilegios nft se marca `enforced: false` honestamente.
5. **Correlacion** (`guardianlib/core.py`): reglas `.nrule` tipo
   `correlation` que unen eventos de motores distintos sobre el mismo sujeto.

## Comandos principales

    nexora-guardian-core status|cycle|expire|events|decisions|restrictions
    nexora-guardian-core mode game|office|forge|hacking|stealth
    nexora-guardian-core rules list|import <fail2ban|suricata|crowdsec> ...
    nexora-guardian-core confirm '<subject_key>' approve|deny
    nexora-guardian-core api            # socket Unix local
    nexora-failguard status|once|test <filtro.nrule> <log>|trust add|expire
    nexora-crowd status|once|reputation <ip>|feed update|consent on|off
    nexora-netshield status|analyze <captura.pcap>|live [if]|rules

## Adaptacion al hardware

`system_class()` clasifica por RAM real (/proc/meminfo): < 4 GB perfil `light`
(intervalo 30 s, correlacion acotada), < 16 GB `balanced`, resto `extended`.
Los cinco modos ajustan intervalo y correlacion, pero NINGUN modo desactiva
Failguard ni la evaluacion del bus (protecciones esenciales). `metrics` solo
reporta valores medidos de verdad (RSS, ticks de CPU de /proc): nunca inventa
resultados.

## Estado

Todo el estado vive en `/var/lib/nexora/guardian` (o
`~/.local/state/nexora/guardian` sin root): `events.jsonl` (bus, con rotacion),
`decisions.jsonl` (registro de decisiones con caducidad y reversion),
`reputation.json` (cache Crowd, decae y caduca), `trustlist.json`,
`consent.json`, `bus.cursor` (consumo incremental).

## Limitaciones declaradas

- Importadores de Fail2ban/Suricata/CrowdSec PARCIALES (ver
  `rules/README.md`; no se afirma compatibilidad completa).
- NetShield: lector pcap Ethernet (IPv4/IPv6/TCP/UDP); sin cabeceras de
  extension IPv6, sin reensamblado TCP, sin pcre. Captura en vivo con
  AF_PACKET pasiva y privilegios.
- Restricciones por IP con nftables; sin nft/root las decisiones se registran
  como propuestas (`enforced: false`).
