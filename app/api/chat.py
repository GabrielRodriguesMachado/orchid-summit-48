import re
from contextlib import suppress
from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from starlette.concurrency import run_in_threadpool

from app import accounts, actions, conversations, gate, graph, handoff, metrics, personality, pii
from app import router as routing
from app.common import (
    ChatRequest,
    ChatResponse,
    GraphResult,
    MetricsKind,
    Outcome,
    Principal,
    RequestContext,
    ServiceEvent,
    Ticket,
    TicketMessage,
    current_request_id,
    get_logger,
    get_settings,
)

from .security import require_role

router = APIRouter()
logger = get_logger(__name__)
Merchant = Annotated[Principal, Depends(require_role("merchant"))]
type Key = tuple[str, str, str]


async def arrival_time() -> datetime:
    return datetime.now(UTC)


Arrival = Annotated[datetime, Depends(arrival_time)]


def _admit(user_id: str) -> None:
    if not accounts.user_exists(user_id):
        raise HTTPException(404, "Unknown user_id")
    wait = gate.check_rate(user_id)
    if wait > 0:
        raise HTTPException(429, "Rate limit exceeded", headers={"Retry-After": str(wait)})


def _restore(answer: ChatResponse, user_id: str) -> ChatResponse:
    answer.response = pii.restore(answer.response, user_id)
    return answer


def _replay(stored: dict[str, object], user_id: str, response: Response) -> ChatResponse:
    response.headers["Idempotent-Replay"] = "true"
    return _restore(ChatResponse.model_validate(stored), user_id)


def _prepare(
    body: ChatRequest, principal: Principal, key: str | None, response: Response
) -> tuple[Key | None, ChatResponse | None]:
    if principal.subject != body.user_id:
        raise HTTPException(403, "Token does not match user_id")
    _admit(body.user_id)
    if key is None:
        return None, None
    identity = (body.user_id, key, sha256(body.model_dump_json().encode()).hexdigest())
    stored = gate.replay(*identity)
    return identity, _replay(stored, body.user_id, response) if stored is not None else None


def _active(user_id: str, request_id: str) -> Ticket | None:
    ticket = handoff.active_ticket(user_id)
    if ticket is None or not handoff.is_expired(ticket):
        return ticket
    notice = personality.fixed(
        "ticket_expired",
        "",
        language=ticket.brief.language,
        ticket_id=ticket.ticket_id,
        hours=get_settings().ticket_expiry_hours,
    )
    graph.resume(
        ServiceEvent("expiry", ticket.ticket_id, notice=notice),
        RequestContext(user_id, request_id, ticket.conversation_id),
    )
    return None


def _human(ticket: Ticket, original: str, masked: str, context: RequestContext) -> GraphResult:
    protocol = ticket.ticket_id
    language = ticket.brief.language
    matches = re.findall(r"GN-[0-9]{8}-[0-9A-F]{8}", original, re.I)
    if all(match.upper() == protocol.upper() for match in matches) and routing.leave_handoff(masked):
        notice = personality.fixed("handoff_closed", masked, language=language, ticket_id=protocol)
        graph.resume(ServiceEvent("merchant_close", protocol, notice=notice), context)
        metrics.add_event("handoff_left")
        return GraphResult("", [], [], None)
    graph.resume(ServiceEvent("merchant_message", protocol, text=masked), context)
    return GraphResult(personality.fixed("handoff_ack", masked, language=language), [], [], protocol)


def _deliver(messages: list[TicketMessage]) -> None:
    if messages:
        handoff.mark_delivered([m.message_id for m in messages])


def _answer(body: ChatRequest, context: RequestContext, ticket: Ticket | None, key: Key | None) -> ChatResponse:
    user_id = body.user_id
    masked = pii.mask(body.message, user_id)
    result = _human(ticket, body.message, masked, context) if ticket else graph.run(masked, context)
    messages = handoff.pending(user_id)
    parts = [m.text for m in messages] + [result.response]
    answer = ChatResponse(
        response="\n\n".join(filter(None, parts)),
        agents=result.agents,
        sources=result.sources,
        ticket_id=result.ticket_id,
        request_id=context.request_id,
        attended_by="human" if ticket and result.ticket_id else "agent",
    )
    if key:
        gate.remember(*key, answer.model_dump())
    answer = _restore(answer, user_id)
    _deliver(messages)
    return answer


def _save(context: RequestContext, kind: MetricsKind, usage: metrics.Usage, start: datetime, outcome: Outcome) -> int:
    latency = int((datetime.now(UTC) - start).total_seconds() * 1000)
    args = (context.request_id, context.conversation_id, kind, usage, latency)
    try:
        if outcome == "error":
            metrics.save(*args, outcome="error")
        else:
            metrics.save(*args)
    except Exception as error:
        logger.error("metrics_save_failed", extra={"error_type": type(error).__name__})
    return latency


def _turn(body: ChatRequest, key: Key | None, response: Response, start: datetime) -> ChatResponse:
    user_id = body.user_id
    if key:
        stored = gate.claim(*key)
        if stored is not None:
            return _replay(stored, user_id, response)
    request_id = current_request_id()
    assert request_id is not None
    context = None
    kind: MetricsKind = "chat"
    with metrics.collect("api") as usage:
        try:
            ticket = _active(user_id, request_id)
            if ticket:
                kind = "human_service"
            conversation = conversations.resolve(
                user_id, pinned_conversation_id=ticket.conversation_id if ticket else None
            )
            context = RequestContext(user_id, request_id, conversation)
            answer = _answer(body, context, ticket, key)
        except Exception as error:
            logger.error("chat_failed", extra={"user_id": user_id, "error_type": type(error).__name__})
            if context:
                _save(context, kind, usage, start, "error")
            with suppress(Exception):
                proposal = actions.pending(user_id)
                if proposal and proposal.request_id == request_id:
                    actions.cancel(user_id)
            raise HTTPException(503, "The assistant is temporarily unavailable", headers={"Retry-After": "5"}) from None
    latency = _save(context, kind, usage, start, "ok")
    logger.info(
        "chat_request",
        extra={
            "user_id": user_id,
            "conversation_id": conversation,
            "attended_by": answer.attended_by,
            "agents": answer.agents,
            "sources": len(answer.sources),
            "latency_ms": latency,
        },
    )
    return answer


@router.post("/chat")
async def chat(
    start: Arrival,
    body: ChatRequest,
    principal: Merchant,
    response: Response,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=64)] = None,
) -> ChatResponse:
    try:
        key, stored = await run_in_threadpool(_prepare, body, principal, idempotency_key, response)
        if stored is not None:
            return stored
        return await gate.run_in_turn(body.user_id, _turn, body, key, response, start)
    except gate.KeyConflict:
        raise HTTPException(
            422, [{"field": "header.idempotency-key", "error": "Key was used with another request body"}]
        ) from None
    except gate.Unfinished:
        raise HTTPException(
            409, "Idempotency-Key was used by a request that did not finish. Send the message again with a new key."
        ) from None
    except gate.Busy:
        raise HTTPException(503, "A previous message is still being processed", headers={"Retry-After": "5"}) from None
    except gate.Unavailable:
        raise HTTPException(503, "Service unavailable") from None


def _pending(user_id: str) -> dict[str, object]:
    request_id = current_request_id()
    assert request_id is not None
    ticket = _active(user_id, request_id)
    messages = handoff.pending(user_id)
    restored = [
        {"author": m.author, "text": pii.restore(m.text, user_id), "created_at": m.created_at} for m in messages
    ]
    _deliver(messages)
    return {
        "messages": restored,
        "ticket_id": ticket.ticket_id if ticket else None,
        "attended_by": "human" if ticket else "agent",
    }


@router.get("/chat/pending")
async def pending(start: Arrival, principal: Merchant) -> dict[str, object]:
    try:
        await run_in_threadpool(_admit, principal.subject)
        return await gate.run_in_turn(principal.subject, _pending, principal.subject)
    except gate.Busy:
        raise HTTPException(503, "A previous message is still being processed", headers={"Retry-After": "5"}) from None
    except gate.Unavailable:
        raise HTTPException(503, "Service unavailable") from None
