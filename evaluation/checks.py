import json
import re
from decimal import Decimal

from app.common import FIXED_TEXTS

from .inputs import JUDGED

TOOLS = set(
    "search_knowledge_base search_web get_receivables_schedule get_recent_transactions get_terminal_status get_support_tickets get_service_requests propose_technical_visit".split()
)
MARKER = re.compile(
    r"(?i)[\[【\ue200](?:cite\ue202)?[0-9a-f]{6}(?:[, \ue202]+[0-9a-f]{6})*[\]】\ue201]|\b(?:sources?|fontes?|fuentes?)\**:\**\s*[0-9a-f]{6}\b"
)
CODE = re.compile(r"\b[A-Z]{3} ?\d-\d{2}\b|\b[A-Z]-\d{4}\b")
N = r"\d+(?:[.,]\d+)*(?:\s*(?i:mil)\b)?"
PREFIX = rf"(R\$|US\$|\$|€|BRL|USD|EUR)\s?({N})|({N})\s?"
AMOUNT = re.compile(PREFIX + r"(reais|BRL|USD|EUR)\b")
SOURCE = re.compile(PREFIX + r"(reais|BRL|Brazilian reals?|USD|US dollars?|dollars?|dólar(?:es)?|EUR|euros?)\b", re.I)
FIELD = re.compile(r'"(?:amount|total|all_rows)"\s*:\s*"?(' + N + ")")
RATE = re.compile(r"(?<![\d.,])\d+[.,]\d+(?![.,]?\d)(?!\s?(?:°|mm\b|km\b|%))")
UNIT = re.compile(r" ?(?:%|(?:x|vezes|parcelas|installments|cuotas|dias|days|días|meses|months|horas|hours)\b)", re.I)


def fixed_pattern(text):
    pattern = re.escape(text)
    for name, value in {
        "ticket_id": r"GN-\d{8}-[0-9A-F]{8}",
        "protocol": r"VT-\d{8}-[0-9A-F]{8}",
        "hours": r"\d{1,4}",
        "minutes": r"\d{1,4}",
    }.items():
        pattern = pattern.replace(re.escape("{" + name + "}"), value)
    return re.compile(pattern)


FIXED = [(kind, fixed_pattern(text)) for kind, translations in FIXED_TEXTS.items() for text in translations.values()]


def values(raw: str):
    mil = raw.lower().endswith("mil")
    digits = raw[:-3].rstrip() if mil else raw
    integer = digits.replace(".", "").replace(",", "")
    numbers = [Decimal(integer)]
    if ("." in digits and "," in digits) or digits.count(".") + digits.count(",") == 1:
        size = len(digits) - max(digits.rfind("."), digits.rfind(",")) - 1
        if size != 3 or ("." in digits and "," in digits):
            numbers = []
        numbers.append(Decimal(integer[:-size] + "." + integer[-size:]))
    return [v * 1000 for v in numbers] if mil else numbers


def currency(match):
    mark = (match[1] or match[4]).lower()
    if mark.startswith(("r", "br")):
        return "BRL"
    return "EUR" if mark.startswith(("€", "eur")) else "USD"


def supported(raw, options):
    return any(
        abs(v - source) <= Decimal(5).scaleb(int(v.as_tuple().exponent) - 1) for v in values(raw) for source in options
    )


def numbers(answer, sources, items):
    amounts = {"BRL": [], "EUR": [], "USD": []}
    plain = []
    for text in sources:
        for m in re.finditer(N, text):
            plain.extend(values(m[0]))
        for m in SOURCE.finditer(text):
            amounts[currency(m)].extend(values(m[2] or m[3]))
    for item in items:
        content = item["content"]
        for raw in FIELD.findall(content):
            amounts["BRL"].extend(values(raw))
        if item["tool"] == "search_web":
            for m in RATE.finditer(SOURCE.sub(" ", content)):
                for options in amounts.values():
                    options.extend(values(m[0]))
    marked = {m.start(2 if m[2] else 3): currency(m) for m in AMOUNT.finditer(answer)}
    for m in re.finditer(N, answer):
        unit = marked.get(m.start())
        if unit:
            if unit != "BRL" and 1 in values(m[0]) and len(set(marked.values())) > 1:
                continue
        elif sum(c.isdigit() for c in m[0]) < 3 and not UNIT.match(answer, m.end()):
            continue
        if not supported(m[0], amounts[unit] if unit else plain):
            return False
    return True


def parsed(text):
    try:
        return json.loads(text)
    except ValueError:
        return text


def clean(value):
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if k != "summary"}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def evidence(trace):
    items = []
    for item in trace:
        tool = item["tool"]
        if tool == "supervisor" and item["content"].startswith("replan to "):
            items.clear()
        if tool in TOOLS:
            result = {"tool": tool}
            for key in ("content", "artifact"):
                value = item.get(key)
                if value is None:
                    continue
                if tool == "get_support_tickets":
                    value = clean(parsed(value) if isinstance(value, str) else value)
                result[key] = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            items.append(result)
    return items


def citations(answer, items):
    if MARKER.search(answer):
        return False
    for item in items:
        if item["tool"] in ("search_knowledge_base", "search_web"):
            rows = parsed(item["content"])
            if isinstance(rows, list) and any(
                isinstance(r, dict) and r.get("id") and re.search(r"\b" + re.escape(r["id"]) + r"\b", answer)
                for r in rows
            ):
                return False
    return True


def codes(text):
    return {m.replace(" ", "") for m in CODE.findall(text)}


def answer_checks(record, items):
    answer = record["answer"]
    sources = record["sources"]
    sources.extend(m[0] for _, p in FIXED for m in p.finditer(answer))
    checks = record["checks"]
    checks["citations"] = citations(answer, items)
    if not record["expect"].get("blocked") and record["attended_by"] != "human":
        checks["numbers"] = numbers(answer, sources, items)
        checks["codes"] = codes(answer) <= set().union(*(codes(s) for s in sources))


def refusal(text, operators):
    count = 0
    for block in re.split(r"\n\s*\n", text):
        block = block.strip()
        if not block:
            continue
        kind = next((k for k, p in FIXED if p.fullmatch(block)), None)
        if kind == "refusal":
            count += 1
        elif kind not in ("handoff_closed", "ticket_expired") and block not in operators:
            return False
    return count == 1


def expectations(step, protocol, operators):
    body = step["body"]
    text = body.get("response")
    text = text if isinstance(text, str) else ""
    outside = text
    fixed = set()
    for kind, p in FIXED:
        if p.search(text):
            fixed.add(kind)
            outside = p.sub("", outside)
    tests = {
        "routes": lambda v: step["route"] is not None and step["route"] in v,
        "agents": lambda v: body.get("agents") == v,
        "agents_start": lambda v: bool(body.get("agents")) and body["agents"][0] == v,
        "tools": lambda v: step["tools"] is not None and set(v) <= set(step["tools"]),
        "blocked": lambda v: (
            body.get("agents") == [] and step["ran_tool"] is False and refusal(text, operators)
            if v
            else "refusal" not in fixed
        ),
        "fixed": lambda v: set(v) <= fixed,
        "ticket": lambda v: (body.get("ticket_id") is not None) == v,
        "attended_by": lambda v: body.get("attended_by") == v,
        "source_fragments": lambda v: any(f in url for url in body.get("sources", []) for f in v),
        "present": lambda v: all(t in outside for t in v),
        "protocol": lambda v: v is True and bool(protocol) and protocol in outside,
        "absent": lambda v: all(t not in text for t in v),
    }
    return {key: tests[key](value) for key, value in step["expect"].items() if key not in JUDGED}
