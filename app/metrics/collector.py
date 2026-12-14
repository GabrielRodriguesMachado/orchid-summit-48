from contextlib import AbstractContextManager
from datetime import datetime
from typing import Literal

from app.common import MetricsEvent, MetricsKind, Outcome, Route


class Usage: ...


def collect(default_step: str) -> AbstractContextManager[Usage]:
    raise NotImplementedError


def add_model_usage(step: str, model: str, input_tokens: int, output_tokens: int, latency_ms: int) -> None:
    raise NotImplementedError


def add_event(event: MetricsEvent) -> None:
    raise NotImplementedError


def set_route(route: Route | Literal["blocked"]) -> None:
    raise NotImplementedError


def save(
    request_id: str, conversation_id: str, kind: MetricsKind, usage: Usage, latency_ms: int, *, outcome: Outcome = "ok"
) -> None:
    raise NotImplementedError


def observe_http(status: int) -> None:
    raise NotImplementedError


def request(request_id: str) -> dict[str, object] | None:
    raise NotImplementedError


def conversation(conversation_id: str) -> dict[str, object] | None:
    raise NotImplementedError


def summary(start: datetime, end: datetime) -> dict[str, object]:
    raise NotImplementedError
