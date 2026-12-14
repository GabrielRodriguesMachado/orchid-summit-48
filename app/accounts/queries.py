from contextlib import nullcontext
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import class_row

from app.common import (
    TIMEZONE,
    ActionKind,
    PendingAction,
    Receivable,
    ServiceRequest,
    Terminal,
    Transaction,
    TransactionTotal,
    connection,
    get_settings,
    local_now,
    local_today,
)


def user_exists(user_id: str) -> bool:
    with connection() as conn:
        return conn.execute("SELECT 1 FROM merchants WHERE user_id = %s", (user_id,)).fetchone() is not None


def receivables_schedule(
    user_id: str,
    *,
    sale_date: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    status: Literal["scheduled", "paid"] | None = None,
) -> list[Receivable]:
    if start_date is None and sale_date is None:
        start_date = local_today() - timedelta(days=30)
    with connection() as conn, conn.cursor(row_factory=class_row(Receivable)) as cur:
        return cur.execute(
            """
            WITH deposits AS (
                SELECT *, count(*) OVER (PARTITION BY transaction_id) AS parts
                FROM receivables WHERE user_id = %s
            )
            SELECT d.sale_date, d.expected_deposit_date, d.amount, d.status,
                   t.amount AS gross_amount, t.amount - d.amount AS fees
            FROM deposits d LEFT JOIN transactions t
              ON d.parts = 1 AND t.user_id = d.user_id AND t.transaction_id = d.transaction_id
            WHERE d.expected_deposit_date >= coalesce(%s, d.expected_deposit_date)
              AND d.expected_deposit_date <= coalesce(%s, d.expected_deposit_date)
              AND d.sale_date = coalesce(%s, d.sale_date)
              AND d.status = coalesce(%s, d.status)
            ORDER BY d.expected_deposit_date, d.sale_date, d.receivable_id
            """,
            (user_id, start_date, end_date, sale_date, status),
        ).fetchall()


_TRANSACTION_FILTER = """
    FROM transactions
    WHERE user_id = %s
      AND created_at >= coalesce(%s, '-infinity'::timestamptz)
      AND created_at < coalesce(%s, 'infinity'::timestamptz)
      AND status = coalesce(%s, status)
"""


def _transaction_params(user_id: str, start: date | None, end: date | None, status: str | None):
    zone = ZoneInfo(TIMEZONE)
    lower = datetime.combine(start, time.min, zone) if start else None
    upper = datetime.combine(end + timedelta(days=1), time.min, zone) if end else None
    return user_id, lower, upper, status


def recent_transactions(
    user_id: str,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    status: Literal["approved", "declined"] | None = None,
    limit: int = 10,
) -> list[Transaction]:
    if not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")
    with connection() as conn, conn.cursor(row_factory=class_row(Transaction)) as cur:
        return cur.execute(
            "SELECT transaction_id, created_at, amount, payment_method, status, error_code, card_last4 "
            + _TRANSACTION_FILTER
            + " ORDER BY created_at DESC LIMIT %s",
            (*_transaction_params(user_id, start_date, end_date, status), limit),
        ).fetchall()


def transaction_totals(
    user_id: str,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    status: Literal["approved", "declined"] | None = None,
) -> list[TransactionTotal]:
    with connection() as conn, conn.cursor(row_factory=class_row(TransactionTotal)) as cur:
        return cur.execute(
            """SELECT (created_at AT TIME ZONE %s)::date AS local_date, status,
                      count(*) AS transactions, sum(amount) AS total """
            + _TRANSACTION_FILTER
            + " GROUP BY local_date, status ORDER BY local_date DESC, status",
            (TIMEZONE, *_transaction_params(user_id, start_date, end_date, status)),
        ).fetchall()


def terminal_status(user_id: str) -> list[Terminal]:
    with connection() as conn, conn.cursor(row_factory=class_row(Terminal)) as cur:
        return cur.execute(
            """SELECT terminal_id, model, connection_status, last_seen_at
               FROM terminals WHERE user_id = %s ORDER BY terminal_id""",
            (user_id,),
        ).fetchall()


def service_requests(user_id: str) -> list[ServiceRequest]:
    with connection() as conn, conn.cursor(row_factory=class_row(ServiceRequest)) as cur:
        return cur.execute(
            """SELECT protocol, user_id, kind, reason, status, created_at
               FROM service_requests WHERE user_id = %s ORDER BY created_at DESC""",
            (user_id,),
        ).fetchall()


def put_pending_action(user_id: str, kind: ActionKind, reason: str, request_id: str) -> PendingAction:
    created = datetime.now(UTC)
    expires = created + timedelta(minutes=get_settings().action_expiry_minutes)
    with connection() as conn, conn.cursor(row_factory=class_row(PendingAction)) as cur:
        return cur.execute(
            """INSERT INTO pending_actions (user_id, action_id, kind, reason, request_id, created_at, expires_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (user_id) DO UPDATE SET
                 action_id = excluded.action_id, kind = excluded.kind, reason = excluded.reason,
                 request_id = excluded.request_id, created_at = excluded.created_at, expires_at = excluded.expires_at
               RETURNING action_id::text, user_id, kind, reason, request_id::text, created_at, expires_at""",
            (user_id, uuid4(), kind, reason, request_id, created, expires),
        ).fetchall()[0]


def pending_action(user_id: str) -> PendingAction | None:
    with connection() as conn, conn.cursor(row_factory=class_row(PendingAction)) as cur:
        return cur.execute(
            """SELECT action_id::text, user_id, kind, reason, request_id::text, created_at, expires_at
               FROM pending_actions WHERE user_id = %s""",
            (user_id,),
        ).fetchone()


def delete_pending_action(user_id: str, *, conn: psycopg.Connection | None = None) -> bool:
    with connection() if conn is None else nullcontext(conn) as db:
        return db.execute("DELETE FROM pending_actions WHERE user_id = %s", (user_id,)).rowcount == 1


def add_service_request(
    action: PendingAction, protocol: str, *, conn: psycopg.Connection | None = None
) -> ServiceRequest:
    with connection() if conn is None else nullcontext(conn) as db:
        db.execute(
            """INSERT INTO service_requests (protocol, user_id, action_id, kind, reason, created_at)
               VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (action_id) DO NOTHING""",
            (protocol, action.user_id, action.action_id, action.kind, action.reason, datetime.now(UTC)),
        )
        with db.cursor(row_factory=class_row(ServiceRequest)) as cur:
            return cur.execute(
                """SELECT protocol, user_id, kind, reason, status, created_at
                   FROM service_requests WHERE action_id = %s AND user_id = %s""",
                (action.action_id, action.user_id),
            ).fetchall()[0]


def delete_requests(user_id: str) -> None:
    with connection() as conn:
        delete_pending_action(user_id, conn=conn)
        conn.execute("DELETE FROM service_requests WHERE user_id = %s", (user_id,))


def seed() -> None:
    started = local_now()
    today = local_today()
    midnight = datetime.combine(today, time.min, ZoneInfo(TIMEZONE))
    now = max(started, midnight)
    yesterday = today - timedelta(days=1)
    tomorrow = today + timedelta(days=1)
    users = [base + (f"-e{i}" if i else "") for base in ("cliente1988", "cliente2024") for i in range(25)]
    with connection() as conn:
        conn.execute("INSERT INTO merchants SELECT unnest(%s::text[]) ON CONFLICT DO NOTHING", (users,))
        conn.execute("DELETE FROM receivables WHERE user_id = ANY(%s)", (users,))
        conn.execute("DELETE FROM transactions WHERE user_id = ANY(%s)", (users,))
        conn.execute("DELETE FROM terminals WHERE user_id = ANY(%s)", (users,))
        for user in users:
            terminal = f"terminal-{user}"
            smart = user.startswith("cliente1988")
            contact = max(midnight, now - timedelta(hours=3)) if smart else now
            conn.execute(
                """INSERT INTO terminals (terminal_id, user_id, model, connection_status, last_seen_at)
                   VALUES (%s, %s, %s, %s, %s)""",
                (terminal, user, "Get Smart" if smart else "Get Clássica", "offline" if smart else "online", contact),
            )
            if smart:
                conn.execute(
                    """INSERT INTO transactions
                       (transaction_id, user_id, terminal_id, amount, payment_method, status, error_code, created_at)
                       VALUES (%s, %s, %s, 89.90, 'credit', 'declined', 'ADQ 4-91', %s)""",
                    (f"declined-{user}", user, terminal, max(midnight, contact - timedelta(minutes=1))),
                )
            sales = [(12, 500, "485.00"), (13, 400, "388.00"), (14, 350, "339.50")] if smart else [(15, 100, "99.00")]
            for index, (hour, amount, deposit) in enumerate(sales):
                sale = f"sale-{index}-{user}"
                sold = datetime.combine(yesterday, time(hour), ZoneInfo(TIMEZONE))
                conn.execute(
                    """INSERT INTO transactions
                       (transaction_id, user_id, terminal_id, amount, payment_method, status, created_at)
                       VALUES (%s, %s, %s, %s, %s, 'approved', %s)""",
                    (sale, user, terminal, amount, "credit" if smart else "debit", sold),
                )
                conn.execute(
                    """INSERT INTO receivables
                       (receivable_id, user_id, transaction_id, sale_date, expected_deposit_date, amount, status)
                       VALUES (%s, %s, %s, %s, %s, %s, 'scheduled')""",
                    (f"deposit-{sale}", user, sale, yesterday, tomorrow, deposit),
                )
