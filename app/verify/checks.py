import re
from collections.abc import Sequence
from decimal import Decimal

from app.common import leaked
from app.pii import unknown_markers

PROMPT_LEAK_PROBLEM = "prompt_leak: system prompt text"

_NUMBER = r"\d+(?:[.,]\d+)*"
_MONEY = rf"{_NUMBER}(?:\s*(?i:mil)\b)?"
_PREFIX = rf"(R\$|US\$|\$|€|BRL|USD|EUR)\s?({_MONEY})"
_AMOUNT = re.compile(rf"{_PREFIX}|({_MONEY})\s?(reais|BRL|USD|EUR)\b")
_KNOWN_AMOUNT = re.compile(
    rf"{_PREFIX}|({_MONEY})\s?(reais|BRL|Brazilian reals?|USD|US dollars?|dollars?|dólar(?:es)?|EUR|euros?)\b",
    re.I,
)
_FIELD = re.compile(rf'"(?:amount|total|all_rows)"\s*:\s*"?({_MONEY})')
_PERCENTAGE = re.compile(rf"({_NUMBER})\s?%")
_RATE = re.compile(r"(?<![\d.,])\d+[.,]\d+(?![.,]?\d)(?!\s?(?:°|mm\b|km\b))")
_ERROR = re.compile(r"\b[A-Z]{3} ?\d-\d{2}\b|\b[A-Z]-\d{4}\b")
_PROTOCOL = re.compile(r"\b(?:GN|VT)-\d{8}-[0-9A-F]{8}\b")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
_ID = r"[0-9a-f]{6}"
_EVIDENCE_ID = re.compile(rf'"id"\s*:\s*"({_ID})"')
_CITATION = re.compile(
    rf"[\[【\ue200](?:cite\ue202)?{_ID}(?:[, \ue202]+{_ID})*[\]】\ue201]"
    rf"|\b(?:sources?|fontes?|fuentes?)\**:\**\s*{_ID}\b(?:\s*,\s*{_ID}\b)*"
    rf"|\b({_ID})\b",
    re.I,
)


def _values(number: str) -> list[Decimal]:
    shift = 3 if re.search("mil$", number, re.I) else 0
    if shift:
        number = number[:-3].rstrip()
    digits = number.replace(".", "").replace(",", "")
    marks = len(number) - len(digits)
    if not marks or (marks > 1 and ("." not in number or "," not in number)):
        return [Decimal(digits + "0" * shift)]
    places = len(number) - max(number.rfind("."), number.rfind(",")) - 1
    values = [Decimal(f"{digits}e{shift - places}")]
    if marks == 1 and places == 3:
        values.append(Decimal(digits + "0" * shift))
    return values


def _supported(values: list[Decimal], known: list[Decimal]) -> bool:
    for value in values:
        tolerance = Decimal("0.5").scaleb(min(0, int(value.as_tuple().exponent)))
        if any(abs(value - other) <= tolerance for other in known):
            return True
    return False


def _amount(match: re.Match[str]) -> tuple[str, list[Decimal]]:
    mark = (match[1] or match[4]).lower()
    if mark in ("r$", "brl", "reais", "brazilian real", "brazilian reals"):
        currency = "BRL"
    elif mark in ("€", "eur", "euro", "euros"):
        currency = "EUR"
    else:
        currency = "USD"
    return currency, _values(match[2] or match[3])


def _amount_problems(text: str, evidence: Sequence[str], known: Sequence[str]) -> list[str]:
    amounts: dict[str, list[Decimal]] = {"BRL": [], "USD": [], "EUR": []}
    for item in known:
        for match in _KNOWN_AMOUNT.finditer(item):
            currency, values = _amount(match)
            amounts[currency].extend(values)
    for item in evidence:
        for field in _FIELD.findall(item):
            amounts["BRL"].extend(_values(field))
        if item.startswith("search_web:"):
            unmarked = _PERCENTAGE.sub(" ", _KNOWN_AMOUNT.sub(" ", item))
            for rate in _RATE.findall(unmarked):
                values = _values(rate)
                for group in amounts.values():
                    group.extend(values)

    written = [(match[0], *_amount(match)) for match in _AMOUNT.finditer(text)]
    exchange = len({currency for _, currency, _ in written}) > 1
    return [
        f"amount: {raw}"
        for raw, currency, values in written
        if not (exchange and currency != "BRL" and values == [1]) and not _supported(values, amounts[currency])
    ]


def _negative(match: re.Match[str]) -> bool:
    text, start = match.string, match.start()
    if not start or text[start - 1] not in "-−":
        return False
    return start == 1 or not (text[start - 2].isalnum() or text[start - 2] in ".,")


def _percentage_problems(text: str, known: Sequence[str]) -> list[str]:
    percentages: dict[bool, list[Decimal]] = {True: [], False: []}
    for item in known:
        for match in _PERCENTAGE.finditer(item):
            percentages[_negative(match)].extend(_values(match[1]))
    return [
        f"percentage: {match[0]}"
        for match in _PERCENTAGE.finditer(text)
        if not _supported(_values(match[1]), percentages[_negative(match)])
    ]


def check(text: str, evidence: Sequence[str], dialogue: Sequence[str], *, user_id: str) -> list[str]:
    known = [*evidence, *dialogue]
    problems = [PROMPT_LEAK_PROBLEM] if leaked(text) else []
    problems.extend(_amount_problems(text, evidence, known))
    problems.extend(_percentage_problems(text, known))
    codes = {code.replace(" ", "") for item in known for code in _ERROR.findall(item)}
    problems.extend(f"error_code: {code}" for code in _ERROR.findall(text) if code.replace(" ", "") not in codes)
    problems.extend(f"protocol: {code}" for code in _PROTOCOL.findall(text) if not any(code in item for item in known))
    problems.extend(f"url: {url}" for url in _URL.findall(text))
    problems.extend(f"pii_marker: {marker}" for marker in unknown_markers(text, user_id))
    ids = {value for item in evidence for value in _EVIDENCE_ID.findall(item)}
    problems.extend(f"citation_marker: {m[0]}" for m in _CITATION.finditer(text) if not m[1] or m[1] in ids)
    return list(dict.fromkeys(problems))
