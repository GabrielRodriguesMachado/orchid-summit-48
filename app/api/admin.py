import asyncio
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app import accounts, auth, conversations, gate, graph, handoff, personality, pii
from app.common import Principal, RequestContext, ServiceEvent, get_settings

from .security import require_role

router = APIRouter(prefix="/admin")


class ErasureRequest(BaseModel):
    user_id: str


def erase(user_id: str, actor: str) -> None:
    for conversation_id in conversations.conversation_ids(user_id):
        graph.clear_history(conversation_id)
    conversations.delete_user(user_id)
    pii.delete_user(user_id)
    accounts.delete_requests(user_id)
    gate.reset(user_id)
    auth.audit(actor, "admin", "merchant_erased", user_id)


@router.post("/erasures", status_code=204)
async def erase_merchant(
    request: ErasureRequest, principal: Annotated[Principal, Depends(require_role("admin"))]
) -> None:
    user_id = request.user_id
    if not await run_in_threadpool(accounts.user_exists, user_id):
        raise HTTPException(404, "Unknown user_id")
    try:
        await gate.run_in_turn(user_id, erase, user_id, principal.subject)
    except gate.Busy:
        raise HTTPException(503, "A previous message is still being processed", headers={"Retry-After": "5"}) from None
    except gate.Unavailable:
        raise HTTPException(503, "Service unavailable") from None


def _expire_ticket(ticket_id: str) -> None:
    ticket = handoff.get_ticket(ticket_id)
    if ticket is None or ticket.status != "open" or not handoff.is_expired(ticket):
        return
    notice = personality.fixed(
        "ticket_expired",
        "",
        language=ticket.brief.language,
        ticket_id=ticket_id,
        hours=get_settings().ticket_expiry_hours,
    )
    graph.resume(
        ServiceEvent("expiry", ticket_id, notice=notice),
        RequestContext(ticket.user_id, str(uuid4()), ticket.conversation_id),
    )


def purge(days: int) -> dict[str, int]:
    before = datetime.now(UTC) - timedelta(days=days)
    for ticket in handoff.overdue():
        with suppress(gate.Busy):
            asyncio.run(gate.run_in_turn(ticket.user_id, _expire_ticket, ticket.ticket_id))
    deleted = 0
    for user_id, conversation_id in conversations.stale(before):
        with suppress(gate.Busy):
            deleted += asyncio.run(gate.run_in_turn(user_id, purge_conversation, conversation_id, before))
    return {
        "conversations": deleted,
        "vault_rows": pii.purge(before),
        "audit_rows": auth.purge(before),
        "idempotency_keys": gate.purge(),
    }


def purge_conversation(conversation_id: str, before: datetime) -> bool:
    if not conversations.is_stale(conversation_id, before):
        return False
    graph.clear_history(conversation_id)
    conversations.delete([conversation_id])
    return True
