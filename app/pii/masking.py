import re
from collections import Counter
from collections.abc import Iterator
from datetime import datetime

from cryptography.fernet import Fernet

from app.common import connection, get_logger, get_settings

logger = get_logger(__name__)
SECURITY_CODE = re.compile(
    r"\b(?:cvv2?|cvc2?|c[óo]digo de seguran[çc]a|c[óo]digo de seguridad|security code)\b[\s:=\-]*(?:(?:é|e|is|es)\b[\s:=\-]*)?(\d{3,4})(?!\d)",
    re.IGNORECASE,
)
PASSWORD = re.compile(
    r"\b(?:senha|password|contrase[ñn]a|pin)\b\s*(?::|=|\b(?:é|e|is|es)\b\s*[:=]?)\s*(\S*?\d\S*?)(?=[.,;!?]*(?:\s|$))(?!\s+(?:d[íi]gitos?|digits?|caracteres|characters?|n[úu]meros|numbers?|letras|letters?)\b)",
    re.IGNORECASE,
)
EMAIL = re.compile(r"[\w.+%\-]+@[\w-]+(?:\.[\w-]+)+")
CNPJ = re.compile(r"(?<!\d)(?:\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}|\d{14})(?!\d)")
CPF = re.compile(r"(?<!\+55)(?<!\+55[ -])(?<!\d)(?:\d{3}\.\d{3}\.\d{3}-\d{2}|\d{11})(?!\d)")
AREA_NUMBER = r"(?:\(\d{2}\)|\d{2})[ -]?\d{4,5}[ -]?\d{4}(?!\d)"
INTERNATIONAL = re.compile(r"\+55[ -]?" + AREA_NUMBER)
PHONE = re.compile(rf"{INTERNATIONAL.pattern}|(?<!\d)(?:{AREA_NUMBER}|\d{{4,5}}-\d{{4}}(?!\d))")
MARKER = re.compile(r"\[(?:EMAIL|CNPJ|CPF|PHONE)_\d+\]")
VAULT_TYPES = ("email", "cnpj", "cpf", "phone")

type Span = tuple[int, int]
type Detection = tuple[int, int, str]


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _document(value: str) -> bool:
    digits = _digits(value)
    if len(set(digits)) == 1:
        return False
    if value != digits:
        return True
    weights = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2) if len(digits) == 14 else tuple(range(11, 1, -1))
    for i in (len(digits) - 2, len(digits) - 1):
        total = sum(int(d) * w for d, w in zip(digits, weights[-i:]))
        if (-total % 11) % 10 != int(digits[i]):
            return False
    return True


def _luhn(digits: str) -> bool:
    total = 0
    for i, digit in enumerate(reversed(digits)):
        n = int(digit) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _cards(text: str) -> Iterator[Span]:
    text = INTERNATIONAL.sub(lambda m: "x" * len(m[0]), text)
    pending = None
    for run in re.finditer(r"\d(?:[\d -]*\d)?", text):
        groups = list(re.finditer(r"\d+(?:-+\d+)*", run[0]))
        for i, first in enumerate(groups):
            digits = ""
            for j in range(i, len(groups)):
                group = groups[j][0]
                if len(group) == 14 and group.isdecimal() and _document(group):
                    break
                digits += group.replace("-", "")
                if len(digits) > 19:
                    break
                if len(digits) >= 13 and _luhn(digits):
                    start, end = run.start() + first.start(), run.start() + groups[j].end()
                    if pending and start < pending[1]:
                        pending = pending[0], max(end, pending[1])
                    else:
                        if pending:
                            yield pending
                        pending = start, end
    if pending:
        yield pending


def _detect(text: str) -> list[Detection]:
    found: list[Detection] = []

    def collect(kind: str, spans: Iterator[Span]) -> None:
        nonlocal text
        parts = []
        pos = 0
        for start, end in spans:
            found.append((start, end, kind))
            parts.extend((text[pos:start], "\0" * (end - start)))
            pos = end
        text = "".join(parts) + text[pos:]

    collect("email", (m.span() for m in EMAIL.finditer(text)))
    collect("card", _cards(text))
    collect("cnpj", (m.span() for m in CNPJ.finditer(text) if _document(m[0])))
    collect("cpf", (m.span() for m in CPF.finditer(text) if _document(m[0])))
    collect("phone", (m.span() for m in PHONE.finditer(text)))
    return sorted(found)


def _key(kind: str, value: str) -> tuple[str, str]:
    return kind, value.lower() if kind == "email" else _digits(value)


def _store(user_id: str, values: list[tuple[str, str]]) -> dict[tuple[str, str], str]:
    cipher = Fernet(get_settings().pii_encryption_key)
    markers = {}
    last: Counter[str] = Counter()
    with connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (user_id,))
        for marker, kind, token in db.execute(
            "SELECT marker, pii_type, encrypted_value FROM pii_vault WHERE user_id = %s", (user_id,)
        ):
            markers[_key(kind, cipher.decrypt(token).decode())] = marker
            last[kind] = max(last[kind], int(marker.split("_")[1][:-1]))
        for kind, value in values:
            key = _key(kind, value)
            if key in markers:
                continue
            last[kind] += 1
            marker = f"[{kind.upper()}_{last[kind]}]"
            db.execute(
                "INSERT INTO pii_vault (user_id,marker,pii_type,encrypted_value) VALUES (%s,%s,%s,%s)",
                (user_id, marker, kind, cipher.encrypt(value.encode()).decode()),
            )
            markers[key] = marker
    return markers


def mask(text: str, user_id: str, *, secrets: bool = True) -> str:
    cvv = password = 0
    if secrets:
        text, cvv = SECURITY_CODE.subn(lambda m: m[0][: -len(m[1])] + "[CVV]", text)
        text, password = PASSWORD.subn(lambda m: m[0][: -len(m[1])] + "[PASSWORD]", text)
    found = _detect(text)
    values = [(kind, text[a:b]) for a, b, kind in found if kind in VAULT_TYPES]
    markers = _store(user_id, values) if values else {}
    counts: dict[str, int] = dict.fromkeys((*VAULT_TYPES, "card"), 0)
    parts = []
    pos = 0
    for start, end, kind in found:
        counts[kind] += 1
        value = text[start:end]
        if kind in VAULT_TYPES:
            label = markers[_key(kind, value)]
        else:
            label = f"[CARD ****{_digits(value)[-4:]}]"
        parts.extend((text[pos:start], label))
        pos = end
    logger.info("pii_masked", extra={"user_id": user_id, "cvv": cvv, "password": password, **counts})
    return "".join(parts) + text[pos:]


def _tokens(user_id: str, markers: list[str]) -> dict[str, str]:
    if not markers:
        return {}
    with connection() as db:
        return dict(
            db.execute(
                "SELECT marker, encrypted_value FROM pii_vault WHERE user_id = %s AND marker = ANY(%s)",
                (user_id, markers),
            )
        )


def restore(text: str, user_id: str) -> str:
    tokens = _tokens(user_id, MARKER.findall(text))

    def resolve(match: re.Match[str]) -> str:
        marker = match[0]
        if marker not in tokens:
            logger.warning("pii_marker_unresolved", extra={"user_id": user_id, "marker": marker})
            return marker
        return Fernet(get_settings().pii_encryption_key).decrypt(tokens[marker]).decode()

    return MARKER.sub(resolve, text)


def redact(text: str) -> str:
    for start, end, kind in reversed(_detect(text)):
        if kind in ("cpf", "card"):
            text = text[:start] + f"[{kind.upper()}]" + text[end:]
    return text


def unknown_markers(text: str, user_id: str) -> list[str]:
    markers = list(dict.fromkeys(MARKER.findall(text)))
    known = _tokens(user_id, markers)
    return [marker for marker in markers if marker not in known]


def delete_user(user_id: str) -> None:
    with connection() as db:
        db.execute("DELETE FROM pii_vault WHERE user_id = %s", (user_id,))


def purge(before: datetime) -> int:
    with connection() as db:
        return db.execute(
            "DELETE FROM pii_vault v WHERE created_at < %s AND NOT EXISTS (SELECT 1 FROM conversations c WHERE c.user_id = v.user_id)",
            (before,),
        ).rowcount
