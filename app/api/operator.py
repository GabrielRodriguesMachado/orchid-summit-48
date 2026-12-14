from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app import auth, gate, graph, handoff, metrics, personality, pii
from app.common import (
    Principal,
    RequestContext,
    ServiceEvent,
    Ticket,
    TicketStatus,
    current_request_id,
    get_logger,
    get_settings,
)

from .security import require_role

router = APIRouter(prefix="/operator/tickets")
Operator = Annotated[Principal, Depends(require_role("operator"))]


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class Closure(BaseModel):
    note: str = Field(min_length=1, max_length=4000)


def _ticket(ticket_id: str) -> Ticket:
    ticket = handoff.get_ticket(ticket_id)
    if ticket is None:
        raise HTTPException(404, "Unknown ticket")
    return ticket


def _owner(ticket_id: str) -> str:
    return _ticket(ticket_id).user_id


def _item(ticket: Ticket) -> dict[str, object]:
    return dict(
        ticket_id=ticket.ticket_id,
        user_id=ticket.user_id,
        status=ticket.status,
        **asdict(ticket.brief),
        opened_at=ticket.opened_at.astimezone(UTC).isoformat(),
        closed_at=ticket.closed_at.astimezone(UTC).isoformat() if ticket.closed_at else None,
        closed_by=ticket.closed_by,
        summary=ticket.summary,
        briefing=ticket.briefing,
    )


def _detail(ticket: Ticket, subject: str) -> dict[str, object]:
    item = _item(ticket)
    for key in ("reason", "summary", "briefing"):
        value = item[key]
        if isinstance(value, str):
            item[key] = pii.restore(value, ticket.user_id)
    item["messages"] = [
        dict(
            author=m.author,
            operator_id=m.operator_id,
            text=pii.restore(m.text, ticket.user_id),
            created_at=m.created_at.astimezone(UTC).isoformat(),
        )
        for m in handoff.messages(ticket.ticket_id)
    ]
    item["transcript"] = [
        dict(role=m["role"], text=pii.restore(m["text"], ticket.user_id))
        for m in graph.transcript(ticket.conversation_id)
    ]
    auth.audit(subject, "operator", "ticket_read", ticket.ticket_id)
    return item


def _context(ticket: Ticket) -> RequestContext:
    request_id = current_request_id()
    assert request_id is not None
    return RequestContext(ticket.user_id, request_id, ticket.conversation_id)


def _resume(event: ServiceEvent, context: RequestContext) -> None:
    try:
        graph.resume(event, context)
    except ValueError:
        raise HTTPException(409, "Ticket is not open") from None


def _expire(ticket: Ticket) -> bool:
    if ticket.status != "open" or not handoff.is_expired(ticket):
        return False
    notice = personality.fixed(
        "ticket_expired",
        "",
        language=ticket.brief.language,
        ticket_id=ticket.ticket_id,
        hours=get_settings().ticket_expiry_hours,
    )
    _resume(ServiceEvent("expiry", ticket.ticket_id, notice=notice), _context(ticket))
    return True


def _check_overdue(ticket_id: str) -> None:
    ticket = handoff.get_ticket(ticket_id)
    if ticket:
        _expire(ticket)


def _list(status: TicketStatus | None) -> dict[str, object]:
    return {"tickets": [_item(t) for t in handoff.list_tickets(status)]}


@router.get("")
async def list_tickets(operator: Operator, status: TicketStatus | None = None) -> dict[str, object]:
    for ticket in await run_in_threadpool(handoff.overdue):
        try:
            await gate.run_in_turn(ticket.user_id, _check_overdue, ticket.ticket_id)
        except gate.Busy:
            continue
        except gate.Unavailable:
            raise HTTPException(503, "Service unavailable") from None
    return await run_in_threadpool(_list, status)


@router.get("/{ticket_id}")
def detail(ticket_id: str, operator: Operator) -> dict[str, object]:
    return _detail(_ticket(ticket_id), operator.subject)


def _writable(ticket_id: str) -> Ticket:
    ticket = _ticket(ticket_id)
    if ticket.status != "open" or _expire(ticket):
        raise HTTPException(409, "Ticket is not open")
    return ticket


def _message(ticket_id: str, text: str, subject: str) -> dict[str, str]:
    ticket = _writable(ticket_id)
    masked = pii.mask(text, ticket.user_id, secrets=False)
    _resume(ServiceEvent("operator_message", ticket_id, masked, subject), _context(ticket))
    return {"ticket_id": ticket_id, "status": "open"}


def _close(ticket_id: str, note: str, subject: str, start: datetime) -> dict[str, object]:
    ticket = _writable(ticket_id)
    context = _context(ticket)
    masked = pii.mask(note, ticket.user_id, secrets=False)
    notice = personality.fixed("handoff_closed", "", language=ticket.brief.language, ticket_id=ticket_id)
    with metrics.collect("handoff_summary") as usage:
        _resume(ServiceEvent("operator_close", ticket_id, masked, subject, notice), context)
    closed = _ticket(ticket_id)
    latency = int((datetime.now(UTC) - start).total_seconds() * 1000)
    try:
        metrics.save(context.request_id, context.conversation_id, "handoff_summary", usage, latency)
    except Exception as error:
        get_logger(__name__).warning("metrics_save_failed", extra={"error_type": type(error).__name__})
    return _detail(closed, subject)


@router.post("/{ticket_id}/messages", status_code=201)
async def send_message(ticket_id: str, body: Message, operator: Operator) -> dict[str, str]:
    user_id = await run_in_threadpool(_owner, ticket_id)
    try:
        return await gate.run_in_turn(user_id, _message, ticket_id, body.text, operator.subject)
    except gate.Busy:
        raise HTTPException(503, "A previous message is still being processed", headers={"Retry-After": "5"}) from None
    except gate.Unavailable:
        raise HTTPException(503, "Service unavailable") from None


@router.post("/{ticket_id}/close")
async def close(ticket_id: str, body: Closure, operator: Operator) -> dict[str, object]:
    start = datetime.now(UTC)
    user_id = await run_in_threadpool(_owner, ticket_id)
    try:
        return await gate.run_in_turn(user_id, _close, ticket_id, body.note, operator.subject, start)
    except gate.Busy:
        raise HTTPException(503, "A previous message is still being processed", headers={"Retry-After": "5"}) from None
    except gate.Unavailable:
        raise HTTPException(503, "Service unavailable") from None
