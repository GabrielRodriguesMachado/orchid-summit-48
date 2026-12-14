import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.accounts import add_service_request, delete_pending_action, pending_action, put_pending_action
from app.auth import audit
from app.common import TIMEZONE, PendingAction, RequestContext, ServiceRequest, connection, get_logger

PROPOSED = "PROPOSAL CREATED: technical visit to check the merchant's card machine and repair or replace it. Nothing is scheduled yet."
logger = get_logger(__name__)


def propose(context: RequestContext, reason: str) -> str:
    reason = re.sub(r"\[([A-Z]+)_\d+\]", r"[\1]", reason)
    put_pending_action(context.user_id, "technical_visit", reason, context.request_id)
    logger.info("action_proposed", extra={"kind": "technical_visit"})
    return PROPOSED


def pending(user_id: str) -> PendingAction | None:
    return pending_action(user_id)


def confirm(context: RequestContext) -> ServiceRequest | None:
    proposal = pending(context.user_id)
    if proposal is None:
        return None
    if proposal.expires_at <= datetime.now(UTC):
        cancel(context.user_id)
        logger.info("action_expired", extra={"kind": proposal.kind})
        return None

    created = proposal.created_at.astimezone(ZoneInfo(TIMEZONE))
    protocol = f"VT-{created:%Y%m%d}-{proposal.action_id[:8].upper()}"
    with connection() as conn:
        request = add_service_request(proposal, protocol, conn=conn)
        audit(actor=context.user_id, role="merchant", action="action_executed", target=protocol, conn=conn)
        delete_pending_action(context.user_id, conn=conn)
    logger.info("action_executed", extra={"kind": proposal.kind, "protocol": protocol})
    return request


def cancel(user_id: str) -> bool:
    return delete_pending_action(user_id)
