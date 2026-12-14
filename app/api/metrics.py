import hmac
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest

from app import auth, graph, metrics
from app.common import Principal, get_settings

from .security import require_role

router = APIRouter(prefix="/metrics")
Analyst = Annotated[Principal, Depends(require_role("analyst"))]


def _found(row: dict[str, object] | None) -> dict[str, object]:
    if row is None:
        raise HTTPException(404, "Not found")
    return row


@router.get("/requests/{request_id}")
def request(request_id: str, analyst: Analyst):
    return _found(metrics.request(request_id))


@router.get("/requests/{request_id}/trace")
def trace(request_id: str, analyst: Analyst):
    row = _found(metrics.request(request_id))
    auth.audit(analyst.subject, "analyst", "trace_read", request_id)
    return {"request_id": request_id, "items": graph.trace(str(row["conversation_id"]), request_id)}


@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: str, analyst: Analyst):
    return _found(metrics.conversation(conversation_id))


@router.get("/summary")
def summary(analyst: Analyst, start: datetime | None = None, end: datetime | None = None):
    end = end or datetime.now(UTC)
    return _found(metrics.summary(start or end - timedelta(hours=24), end))


@router.get("/prometheus")
def prometheus(authorization: Annotated[str | None, Header()] = None):
    token = get_settings().metrics_token
    if token and not hmac.compare_digest((authorization or "").encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Invalid or missing token", headers={"WWW-Authenticate": "Bearer"})
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)
