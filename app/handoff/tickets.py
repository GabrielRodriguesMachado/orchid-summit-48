from datetime import UTC, datetime, timedelta
from secrets import token_hex
from typing import LiteralString
from zoneinfo import ZoneInfo

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from psycopg import Connection

from app import pii
from app.common import (
    TIMEZONE,
    MessageAuthor,
    RequestContext,
    Ticket,
    TicketBrief,
    TicketMessage,
    TicketStatus,
    connection,
    get_logger,
    get_settings,
    guard_prompt,
    local_today,
)

from .prompts import SUMMARY

logger = get_logger(__name__)
EXPIRED_SUMMARY = "Nenhum atendente respondeu nas últimas {hours} horas. O protocolo expirou."
MERCHANT_SUMMARY = "Encerrado pelo lojista."

_SELECT = """
SELECT ticket_id, user_id, conversation_id::text, status, trigger, reason, route, agents, language,
       opened_at, closed_at, summary, closed_by, briefing
FROM tickets JOIN conversations USING (conversation_id)
"""
_WAIT_START = """
COALESCE((SELECT max(created_at) FROM ticket_messages m
          WHERE m.ticket_id = tickets.ticket_id AND author = 'operator'), opened_at)
"""


def _ticket(row: tuple) -> Ticket:
    return Ticket(row[0], row[1], row[2], row[3], TicketBrief(*row[4:9]), *row[9:])


def _find(conn: Connection, ticket_id: str) -> Ticket | None:
    row = conn.execute(_SELECT + " WHERE ticket_id = %s", (ticket_id,)).fetchone()
    return _ticket(row) if row else None


def open_ticket(context: RequestContext, brief: TicketBrief, *, briefing: str | None = None) -> Ticket:
    ticket_id = f"GN-{local_today():%Y%m%d}-{token_hex(4).upper()}"
    with connection() as conn:
        inserted = conn.execute(
            """
            INSERT INTO tickets(ticket_id, conversation_id, status, trigger, reason, route, agents, language, briefing)
            VALUES (%s, %s, 'open', 'merchant_request', %s, %s, %s, %s, %s)
            ON CONFLICT (conversation_id) WHERE status = 'open' DO NOTHING
            """,
            (ticket_id, context.conversation_id, brief.reason, brief.route, brief.agents, brief.language, briefing),
        )
        row = conn.execute(
            _SELECT + " WHERE conversation_id = %s AND status = 'open'", (context.conversation_id,)
        ).fetchone()
        assert row is not None
    if inserted.rowcount:
        logger.info("ticket_opened", extra={"ticket_id": ticket_id})
    return _ticket(row)


def _tickets(where: LiteralString, *args: object) -> list[Ticket]:
    with connection() as conn:
        return [_ticket(row) for row in conn.execute(_SELECT + where + " ORDER BY opened_at DESC", args)]


def active_ticket(user_id: str) -> Ticket | None:
    with connection() as conn:
        row = conn.execute(
            _SELECT + " WHERE user_id = %s AND status = 'open' ORDER BY opened_at DESC LIMIT 1", (user_id,)
        ).fetchone()
        return _ticket(row) if row else None


def get_ticket(ticket_id: str) -> Ticket | None:
    with connection() as conn:
        return _find(conn, ticket_id)


def list_tickets(status: TicketStatus | None = None) -> list[Ticket]:
    return _tickets(" WHERE status = %s", status) if status is not None else _tickets("")


def tickets_of(user_id: str) -> list[Ticket]:
    return _tickets(" WHERE user_id = %s", user_id)


def _cutoff() -> datetime:
    return datetime.now(UTC) - timedelta(hours=get_settings().ticket_expiry_hours)


def _expired(conn: Connection, ticket_id: str) -> bool:
    row = conn.execute(
        "SELECT " + _WAIT_START + " FROM tickets WHERE ticket_id = %s AND status = 'open'", (ticket_id,)
    ).fetchone()
    return bool(row and row[0] <= _cutoff())


def is_expired(ticket: Ticket) -> bool:
    with connection() as conn:
        return ticket.status == "open" and _expired(conn, ticket.ticket_id)


def overdue() -> list[Ticket]:
    return _tickets(" WHERE status = 'open' AND " + _WAIT_START + " <= %s", _cutoff())


def _lock(conn: Connection, ticket_id: str, *, expiring: bool = False) -> bool:
    row = conn.execute("SELECT status FROM tickets WHERE ticket_id = %s FOR UPDATE", (ticket_id,)).fetchone()
    if row and row[0] == "open" and _expired(conn, ticket_id) == expiring:
        return True
    if expiring:
        return False
    raise ValueError("Ticket is not open")


def add_message(ticket_id: str, author: MessageAuthor, text: str, *, operator_id: str | None = None) -> None:
    with connection() as conn:
        _lock(conn, ticket_id)
        now = datetime.now(UTC)
        conn.execute(
            """INSERT INTO ticket_messages(ticket_id,author,body,operator_id,created_at,delivered_at)
        VALUES (%s,%s,%s,%s,%s,%s)""",
            (
                ticket_id,
                author,
                text,
                operator_id if author == "operator" else None,
                now,
                now if author == "merchant" else None,
            ),
        )


_MESSAGES = "SELECT message_id, ticket_id, author, body, created_at, operator_id FROM ticket_messages "


def messages(ticket_id: str) -> list[TicketMessage]:
    with connection() as conn:
        return [
            TicketMessage(*row)
            for row in conn.execute(_MESSAGES + "WHERE ticket_id = %s ORDER BY created_at, message_id", (ticket_id,))
        ]


def pending(user_id: str) -> list[TicketMessage]:
    with connection() as conn:
        return [
            TicketMessage(*row)
            for row in conn.execute(
                _MESSAGES
                + """
        JOIN tickets USING(ticket_id) JOIN conversations USING(conversation_id)
        WHERE user_id = %s AND delivered_at IS NULL ORDER BY created_at, message_id""",
                (user_id,),
            )
        ]


def mark_delivered(message_ids: list[int]) -> None:
    if message_ids:
        with connection() as conn:
            conn.execute(
                "UPDATE ticket_messages SET delivered_at = %s WHERE message_id = ANY(%s) AND delivered_at IS NULL",
                (datetime.now(UTC), message_ids),
            )


def _finish(
    conn: Connection,
    ticket_id: str,
    notice: str,
    closed_by: str,
    summary: str,
    *,
    note: str | None = None,
    action: str = "close",
) -> Ticket:
    if note is None:
        lines = [
            f"atendente: {body}"
            for (body,) in conn.execute(
                """
            SELECT body FROM ticket_messages WHERE ticket_id = %s AND author = 'operator'
            ORDER BY created_at, message_id""",
                (ticket_id,),
            )
        ]
        if lines:
            summary = "\n".join([summary, "Mensagens do atendente:", *lines])
    now = datetime.now(UTC)
    conn.execute(
        """UPDATE tickets SET status='closed', closed_at=%s, closed_by=%s, summary=%s,
                 operator_note=%s, close_action=%s WHERE ticket_id=%s""",
        (now, closed_by, summary, note, action, ticket_id),
    )
    ticket = _find(conn, ticket_id)
    assert ticket is not None
    conn.execute("UPDATE conversations SET last_activity_at=%s WHERE conversation_id=%s", (now, ticket.conversation_id))
    conn.execute(
        "INSERT INTO ticket_messages(ticket_id,author,body,created_at) VALUES (%s,'agent',%s,%s)",
        (ticket_id, notice, now),
    )
    return ticket


def expire(ticket_id: str, notice: str) -> None:
    with connection() as conn:
        if not _lock(conn, ticket_id, expiring=True):
            return
        summary = EXPIRED_SUMMARY.format(hours=get_settings().ticket_expiry_hours)
        _finish(conn, ticket_id, notice, "system", summary, action="expired")
    logger.info("ticket_expired", extra={"ticket_id": ticket_id})


def close(ticket_id: str, note: str, *, closed_by: str, notice: str, model: BaseChatModel | None = None) -> Ticket:
    ticket = get_ticket(ticket_id)
    if ticket is None or ticket.status != "open":
        raise ValueError("Ticket is not open")
    if model is None:
        settings = get_settings()
        model = ChatOpenAI(model=settings.chat_model, timeout=settings.model_timeout_seconds, max_retries=1)
    prompt = guard_prompt(SUMMARY.format(today=local_today().isoformat()))
    request = "\n".join([note, *(f"{m.author}: {m.text}" for m in messages(ticket_id))])
    reply = model.invoke([SystemMessage(prompt), HumanMessage(request)])
    summary = pii.mask(reply.text.strip(), ticket.user_id)
    with connection() as conn:
        _lock(conn, ticket_id)
        closed = _finish(conn, ticket_id, notice, closed_by, summary, note=note)
    logger.info("ticket_closed", extra={"ticket_id": ticket_id})
    return closed


def close_by_merchant(ticket_id: str, notice: str) -> Ticket:
    with connection() as conn:
        _lock(conn, ticket_id)
        ticket = _finish(conn, ticket_id, notice, "merchant", MERCHANT_SUMMARY)
    logger.info("ticket_closed", extra={"ticket_id": ticket_id})
    return ticket


def history_note(ticket: Ticket) -> str:
    zone = ZoneInfo(TIMEZONE)
    assert ticket.closed_at is not None
    return (
        f"A human attendant handled this conversation from {ticket.opened_at.astimezone(zone):%Y-%m-%dT%H:%M} "
        f"to {ticket.closed_at.astimezone(zone):%Y-%m-%dT%H:%M} Brasília time. Protocol: {ticket.ticket_id}. Summary: {ticket.summary}"
    )
