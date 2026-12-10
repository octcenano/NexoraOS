# Reglas de Nexora Guardian (.nrule)

Formato propio: JSON, una regla por fichero con extension `.nrule`. El
validador (`guardianlib.rules.validate_rule`) rechaza cualquier regla
invalida; Guardian Core lista los errores en `status.warnings` en lugar de
cargar reglas rotas.

## Tipos

### failguard
```json
{
  "type": "failguard",
  "name": "sshd-auth-failures",
  "path": "journal:sshd",
  "pattern": "Failed password for (?:invalid user )?(?P<user>\\S+) from (?P<ip>[0-9a-fA-F.:]+)",
  "threshold": 5,
  "window": 600,
  "ban_seconds": 600
}
```
- `path`: fichero de log o `journal:<unidad>` (journalctl).
- `pattern`: regex Python con grupos con nombre `ip` y/o `user`.
- `threshold`/`window`: fallos permitidos en la ventana (segundos).
- `ban_seconds`: duracion de la restriccion temporal (siempre con caducidad).

### netshield
```json
{
  "type": "netshield",
  "name": "example-http-banner",
  "proto": "tcp",
  "dst_port": "80",
  "content": "Server: NexoraOS",
  "severity": "info",
  "msg": "descripcion"
}
```
- `proto`: tcp, udp o any; `src_port`/`dst_port`: numero o "any".
- `content`: literal en el payload, o `hex`: bytes en hexadecimal.
- Inspeccion estrictamente pasiva: el motor nunca inyecta ni altera trafico.

### correlation
```json
{
  "type": "correlation",
  "name": "recon-then-auth",
  "window": 300,
  "conditions": [ {"kind": "port_scan"}, {"kind": "auth_failure"} ]
}
```
Correlaciona eventos de motores distintos sobre el MISMO sujeto (misma IP o
usuario) dentro de la ventana. Correlacionar aumenta el riesgo y el nivel de
respuesta, no bloquea por si solo.

### scenario
```json
{
  "type": "scenario",
  "name": "repeat-bad-reputation",
  "window": 120,
  "threshold": 3,
  "conditions": [ {"field": "ip", "value": "*"} ]
}
```
Escenarios de Crowd: N sujetos distintos (`threshold`) que cumplen la
condicion en la ventana. `value: "*"` acepta cualquier valor del campo.

## Importadores (PARCIALES - limitaciones declaradas)

| Origen | Comando | Estado |
|---|---|---|
| Fail2ban (`failregex`) | `nexora-guardian-core rules import fail2ban <fichero> <nombre>` | Parcial |
| Suricata/ET-open | `nexora-guardian-core rules import suricata <fichero>` | Parcial |
| CrowdSec (escenarios) | `nexora-guardian-core rules import crowdsec <fichero> <nombre>` | Parcial |

NO existe compatibilidad completa con ninguno de los tres formatos. Diferencias:

- **Fail2ban**: se convierte el subconjunto habitual de `failregex` con
  `<HOST>` y `<USER>`. Sin `ignoreregex`, sin `datepattern`, sin
  `journalmatch` (use `path: "journal:<unidad>"` en la regla resultante), sin
  prefijos de daemon `%(__prefix_line)s` (se eliminan del patron), sin
  multilínea de fail2ban 1.1.
- **Suricata**: solo reglas `alert tcp/udp` con puertos simples y opciones
  `msg`, `content` (literal y `|hex|`), `sid`, `rev`, `severity` y `flow`
  (ignorado). Sin `pcre`, sin `http_*`/`tls.*`/`dns.*`, sin `flowbits`, sin
  `threshold`/`detection_filter`, sin grupos de puertos ni variables de red
  (`$HOME_NET` se trata como `any` con aviso), sin `<>` bidireccional, un
  solo `content` por regla. Las reglas `drop`/`pass` se omiten con aviso.
- **CrowdSec**: solo expresiones `evt.Meta.X == 'valor'` y
  `Count(evt.Meta.X) > N` sobre `filter:`. Sin la maquina de leaky buckets
  completa, sin scopes avanzados ni parsers enriquecidos.

Cada importador emite avisos por linea no convertible y el resultado lleva
`"imported_from": "...(parcial)"` para trazabilidad.
