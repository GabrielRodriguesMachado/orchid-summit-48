from datetime import date
from typing import Literal

import psycopg

from app.common import ActionKind, PendingAction, Receivable, ServiceRequest, Terminal, Transaction, TransactionTotal


def user_exists(user_id: str) -> bool:
    raise NotImplementedError


def receivables_schedule(
    user_id: str,
    *,
    sale_date: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    status: Literal["scheduled", "paid"] | None = None,
) -> list[Receivable]:
    raise NotImplementedError


def recent_transactions(
    user_id: str,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    status: Literal["approved", "declined"] | None = None,
    limit: int = 10,
) -> list[Transaction]:
    raise NotImplementedError


def transaction_totals(
    user_id: str,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    status: Literal["approved", "declined"] | None = None,
) -> list[TransactionTotal]:
    raise NotImplementedError


def terminal_status(user_id: str) -> list[Terminal]:
    raise NotImplementedError


def service_requests(user_id: str) -> list[ServiceRequest]:
    raise NotImplementedError


def put_pending_action(user_id: str, kind: ActionKind, reason: str, request_id: str) -> PendingAction:
    raise NotImplementedError


def pending_action(user_id: str) -> PendingAction | None:
    raise NotImplementedError


def delete_pending_action(user_id: str, *, conn: psycopg.Connection | None = None) -> bool:
    raise NotImplementedError


def add_service_request(
    action: PendingAction, protocol: str, *, conn: psycopg.Connection | None = None
) -> ServiceRequest:
    raise NotImplementedError


def delete_requests(user_id: str) -> None:
    raise NotImplementedError


def seed() -> None:
    raise NotImplementedError
