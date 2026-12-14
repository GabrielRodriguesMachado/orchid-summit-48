from datetime import datetime

import psycopg

from app.common import AuditAction, Principal, Role


class InvalidToken(Exception): ...


def issue_token(subject: str, role: Role, private_key: str) -> str:
    raise NotImplementedError


def new_key_pair() -> tuple[str, str]:
    raise NotImplementedError


def verify_token(token: str) -> Principal:
    raise NotImplementedError


def audit(actor: str, role: Role, action: AuditAction, target: str, *, conn: psycopg.Connection | None = None) -> None:
    raise NotImplementedError


def purge(before: datetime) -> int:
    raise NotImplementedError
