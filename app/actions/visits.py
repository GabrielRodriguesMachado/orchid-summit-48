from app.common import PendingAction, RequestContext, ServiceRequest


def propose(context: RequestContext, reason: str) -> str:
    raise NotImplementedError


def pending(user_id: str) -> PendingAction | None:
    raise NotImplementedError


def confirm(context: RequestContext) -> ServiceRequest | None:
    raise NotImplementedError


def cancel(user_id: str) -> bool:
    raise NotImplementedError


PROPOSED = "PROPOSAL CREATED: technical visit to check the merchant's card machine and repair or replace it. Nothing is scheduled yet."
