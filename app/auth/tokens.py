import re
from base64 import urlsafe_b64decode, urlsafe_b64encode
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import get_args

import jwt
import psycopg
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

from app.common import AuditAction, Principal, Role, connection, current_request_id, get_settings


class InvalidToken(Exception): ...


def issue_token(subject: str, role: Role, private_key: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", private_key):
        raise ValueError("AUTH_PRIVATE_KEY is not an Ed25519 private key")
    key = Ed25519PrivateKey.from_private_bytes(urlsafe_b64decode(private_key + "="))
    settings = get_settings()
    now = datetime.now(UTC)
    claims = {
        "iss": settings.auth_issuer,
        "aud": settings.auth_audience,
        "sub": subject,
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.auth_token_minutes),
    }
    return jwt.encode(claims, key, algorithm="EdDSA")


def new_key_pair() -> tuple[str, str]:
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return urlsafe_b64encode(private).decode().rstrip("="), urlsafe_b64encode(public).decode().rstrip("=")


@cache
def _public_key(text: str) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(urlsafe_b64decode(text + "="))


def verify_token(token: str) -> Principal:
    settings = get_settings()
    try:
        claims = jwt.decode(
            token,
            _public_key(settings.auth_public_key),
            algorithms=["EdDSA"],
            audience=settings.auth_audience,
            issuer=settings.auth_issuer,
            options={"require": ["iss", "aud", "sub", "role", "exp"]},
        )
    except jwt.InvalidTokenError as error:
        raise InvalidToken(type(error).__name__) from None
    if claims["role"] not in get_args(Role):
        raise InvalidToken("Invalid role")
    if not claims["sub"].strip():
        raise InvalidToken("Invalid subject")
    return Principal(claims["sub"], claims["role"])


def audit(actor: str, role: Role, action: AuditAction, target: str, *, conn: psycopg.Connection | None = None) -> None:
    with connection() if conn is None else nullcontext(conn) as db:
        db.execute(
            "INSERT INTO audit_log (actor, role, action, target, request_id) VALUES (%s, %s, %s, %s, %s)",
            (actor, role, action, target, current_request_id()),
        )


def purge(before: datetime) -> int:
    with connection() as conn:
        return conn.execute("DELETE FROM audit_log WHERE created_at < %s", (before,)).rowcount
