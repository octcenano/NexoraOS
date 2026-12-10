"""Formato de reglas propio de Nexora Guardian (.nrule) e importadores parciales.

Formato propio: JSON, una regla por objeto, campos segun `type`:
  - "failguard":  filtro de log (patron, umbral, ventana, ban)
  - "netshield":  regla de red (proto, puertos, contenido)
  - "correlation": correlacion de eventos entre motores
  - "scenario":   escenario Crowd (secuencia de condiciones)

Importadores: son PARCIALES y se declara cada limitacion. Nunca se afirma
compatibilidad completa (ver docs/GUARDIAN.md y rules/README.md).
"""
import json
import re
from pathlib import Path

RULE_TYPES = ("failguard", "netshield", "correlation", "scenario")


class RuleError(ValueError):
    pass


def validate_rule(rule):
    if not isinstance(rule, dict):
        raise RuleError("la regla debe ser un objeto JSON")
    rtype = rule.get("type")
    if rtype not in RULE_TYPES:
        raise RuleError("type invalido: %r (validos: %s)" % (rtype, ", ".join(RULE_TYPES)))
    if not rule.get("name") or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", rule["name"]):
        raise RuleError("name invalido (minusculas, numeros, . _ -; max 64)")
    if rtype == "failguard":
        try:
            re.compile(rule["pattern"])
        except (KeyError, re.error) as exc:
            raise RuleError("failguard.pattern invalido: %s" % exc)
        for field in ("threshold", "window", "ban_seconds"):
            value = rule.get(field)
            if not isinstance(value, int) or value <= 0:
                raise RuleError("failguard.%s debe ser entero positivo" % field)
    elif rtype == "netshield":
        proto = str(rule.get("proto", "any")).lower()
        if proto not in ("tcp", "udp", "any"):
            raise RuleError("netshield.proto invalido: %r" % proto)
        if not rule.get("content") and not rule.get("hex") and "dst_port" not in rule:
            raise RuleError("netshield exige content, hex o dst_port")
        if rule.get("hex"):
            cleaned = rule["hex"].replace(" ", "").replace("|", "")
            if len(cleaned) % 2 or not re.fullmatch(r"[0-9a-fA-F]+", cleaned):
                raise RuleError("netshield.hex invalido")
    elif rtype == "correlation":
        conditions = rule.get("conditions")
        if not isinstance(conditions, list) or len(conditions) < 2:
            raise RuleError("correlation exige >= 2 condiciones")
        if not isinstance(rule.get("window"), int) or rule["window"] <= 0:
            raise RuleError("correlation.window debe ser entero positivo")
    elif rtype == "scenario":
        if not isinstance(rule.get("conditions"), list) or not rule["conditions"]:
            raise RuleError("scenario exige conditions")
        if not isinstance(rule.get("window"), int) or rule["window"] <= 0:
            raise RuleError("scenario.window debe ser entero positivo")
    return True


def load_rules(paths):
    """Carga y valida un conjunto de ficheros .nrule (JSON, una regla por fichero)."""
    rules = []
    for path in paths:
        path = Path(path)
        if path.is_dir():
            paths_ext = sorted(path.glob("*.nrule"))
        else:
            paths_ext = [path]
        for file in paths_ext:
            rule = json.loads(file.read_text(encoding="utf-8"))
            validate_rule(rule)
            rules.append(rule)
    return rules


# --------------------------------------------------------------------------
# Importador Fail2ban (PARCIAL)
# --------------------------------------------------------------------------

def import_fail2ban_filter(text, name, *, threshold=5, window=600, ban_seconds=600):
    """Convierte un filtro fail2ban (failregex) a reglas failguard.

    Compatibilidad PARCIAL. Se implementa el subconjunto habitual de
    failregex con grupos <HOST> y <USER>. Limitaciones declaradas:
      - Sin expansion de prefijos de daemon (`__prefix_line` se ignora).
      - Sin ignorregex, sin datepattern, sin journalmatch (el filtro
        failguard puede apuntar a journal por unidad aparte).
      - Sin multitple-line ni heredoc de fail2ban 1.1.
    """
    rules = []
    warnings = []
    regexes = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("journalmatch") or line.startswith("ignoreregex"):
            warnings.append("directiva sin equivalente ignorada: %s" % line.split("=")[0])
            continue
        if line.startswith("failregex"):
            continue
        line = re.sub(r"^(?:\s*\^?)", "", line)
        if "<HOST>" not in line:
            warnings.append("failregex sin <HOST> ignorado: %s" % line[:60])
            continue
        regexes.append(line)
    if not regexes:
        raise RuleError("sin failregex convertibles (se exige <HOST>)")
    pattern = "|".join("(?:%s)" % _f2b_to_python(r, warnings) for r in regexes)
    rule = {
        "type": "failguard",
        "name": name,
        "pattern": pattern,
        "threshold": threshold,
        "window": window,
        "ban_seconds": ban_seconds,
        "imported_from": "fail2ban (parcial)",
    }
    validate_rule(rule)
    rules.append(rule)
    return rules, warnings


def _f2b_to_python(line, warnings):
    out = line.replace("<HOST>", r"(?P<ip>[0-9a-fA-F.:]+)")
    out = out.replace("<USER>", r"(?P<user>\S+)")
    if "<CIDR>" in out or "<SUBNET>" in out or "<F-ID>" in out or "<F-USER>" in out:
        warnings.append("etiqueta fail2ban avanzada sin soporte: %s" % line[:60])
    return out


# --------------------------------------------------------------------------
# Importador Suricata (PARCIAL)
# --------------------------------------------------------------------------

_SURICATA_HEADER = re.compile(
    r"^\s*(alert|drop|pass)\s+(tcp|udp|icmp|ip)\s+"
    r"(?P<src>\S+)\s+(?P<sport>\S+)\s+(?P<dir><->|->|<>)\s+"
    r"(?P<dst>\S+)\s+(?P<dport>\S+)\s*\((?P<opts>.*)\)\s*$")


def _port_field(field, warnings):
    field = field.strip()
    if field in ("any", "$EXTERNAL_NET", "$HOME_NET", "$HTTP_PORTS"):
        if field != "any":
            warnings.append("variable suricata tratada como any: %s" % field)
        return "any"
    if field.startswith("["):
        warnings.append("grupos de puertos sin soporte, tratados como any: %s" % field)
        return "any"
    if field.startswith("!"):
        warnings.append("negacion de puertos sin soporte, tratada como any: %s" % field)
        return "any"
    return field


def import_suricata_rules(text, *, severity_default="medium"):
    """Importa un subconjunto de reglas Suricata/ET-open a reglas netshield.

    Compatibilidad PARCIAL. Soporta: alert tcp/udp con puertos simples y
    opciones msg, content (literal y |hex|), sid, rev, severity, flow
    (established se ignora). Limitaciones declaradas:
      - Sin pcre, http_* , tls.*, dns.*, flowbits, threshold, detection_filter.
      - Un solo content por regla (se toma el primero); distance/within/offset
        avanzados se descartan con aviso.
      - Redes ($HOME_NET etc.) se tratan como any.
      - Reglas drop/pass se registran como aviso y se omiten.
    """
    rules = []
    warnings = []
    sid = 2_000_000
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _SURICATA_HEADER.match(line)
        if not m:
            warnings.append("linea %d: formato no convertible, omitida" % lineno)
            continue
        if m.group(1) != "alert":
            warnings.append("linea %d: accion %s omitida (solo alert)" % (lineno, m.group(1)))
            continue
        if m.group("dir") == "<>":
            warnings.append("linea %d: direccion <> sin soporte, omitida" % lineno)
            continue
        opts = m.group("opts")
        msg = _opt_first(opts, "msg")
        content = _extract_content(opts, warnings, lineno)
        sid_opt = _opt_first(opts, "sid")
        sev_opt = _opt_first(opts, "severity")
        proto = m.group(2)
        if proto == "icmp":
            warnings.append("linea %d: icmp sin soporte de contenido, omitida" % lineno)
            continue
        rule = {
            "type": "netshield",
            "name": "suricata-%s" % (sid_opt or sid),
            "proto": proto,
            "src_port": _port_field(m.group("sport"), warnings),
            "dst_port": _port_field(m.group("dport"), warnings),
            "severity": _map_severity(sev_opt, severity_default),
            "imported_from": "suricata (parcial)",
        }
        if msg:
            rule["msg"] = msg
        if content is not None:
            rule["content"] = content
        if not content and "dst_port" not in rule:
            warnings.append("linea %d: sin contenido ni puertos, omitida" % lineno)
            continue
        try:
            validate_rule(rule)
        except RuleError as exc:
            warnings.append("linea %d: regla invalida (%s), omitida" % (lineno, exc))
            continue
        sid += 1
        rules.append(rule)
    return rules, warnings


def _opt_first(opts, key):
    m = re.search(r"\b%s\s*:\s*([^;]+);" % re.escape(key), opts)
    if not m:
        return None
    value = m.group(1).strip()
    if key == "msg":
        value = value.strip('"')
    return value


def _extract_content(opts, warnings, lineno):
    m = re.search(r'\bcontent\s*:\s*"([^"]*)"\s*;', opts)
    if not m:
        return None
    raw = m.group(1)
    if "distance" in opts[opts.index("content"):] and re.search(
            r"content\s*:\s*\"%s\"\s*;.*\b(?:distance|within|offset)\s*:" % re.escape(raw), opts):
        warnings.append("linea %d: content con distance/within/offset reducido a literal" % lineno)
    parts = []
    for token in re.split(r"(\|[^|]*\|)", raw):
        if token.startswith("|") and token.endswith("|"):
            hexpart = token[1:-1].replace(" ", "")
            if len(hexpart) % 2 or not re.fullmatch(r"[0-9a-fA-F]*", hexpart):
                warnings.append("linea %d: hex invalido en content, omitido" % lineno)
                continue
            try:
                parts.append(bytes.fromhex(hexpart).decode("latin-1"))
            except ValueError:
                warnings.append("linea %d: hex no convertible" % lineno)
        else:
            parts.append(token)
    return "".join(parts) or None


def _map_severity(sev, default):
    try:
        code = int(sev)
    except (TypeError, ValueError):
        return default
    return {1: "high", 2: "high", 3: "medium"}.get(code, "low")


# --------------------------------------------------------------------------
# Importador CrowdSec (PARCIAL)
# --------------------------------------------------------------------------

def import_crowdsec_scenario(text, name, *, window=120):
    """Importa un escenario CrowdSec sencillo a regla scenario de Crowd.

    Compatibilidad PARCIAL. Solo expresiones de la forma
      `evt.Meta.<campo> == 'valor' && Count(evt.Meta.<campo>) > N`
    con filtro por tipo de evento. Limitaciones: sin la maquina de estados
    completa de CrowdSec, sin leaky buckets con overwrite/scope complejo ni
    parsers enriquecidos; los escenarios no convertibles se listan como
    avisos y se omiten.
    """
    warnings = []
    conditions = []
    threshold = 5
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("type:") \
                or line.startswith("name:") or line.startswith("description:"):
            continue
        if line.startswith("filter:"):
            expr = line.split(":", 1)[1].strip().strip("'\"")
            m = re.search(r"evt\.Meta\.(\w+)\s*==\s*'([^']*)'", expr)
            if m:
                conditions.append({"field": m.group(1), "value": m.group(2)})
            else:
                warnings.append("filter no convertible: %s" % expr[:70])
            continue
        m = re.search(r"Count\(evt\.Meta\.(\w+)\)\s*([><=]=?)\s*(\d+)", line)
        if m and m.group(2) in (">", ">="):
            conditions.append({"field": m.group(1), "count_field": m.group(1)})
            threshold = max(1, int(m.group(3)))
            continue
        if line:
            warnings.append("linea no convertible: %s" % line[:70])
    if not conditions:
        raise RuleError("escenario crowdsec no convertible")
    rule = {
        "type": "scenario",
        "name": name,
        "conditions": conditions,
        "threshold": threshold,
        "window": window,
        "imported_from": "crowdsec (parcial)",
    }
    validate_rule(rule)
    return rule, warnings
