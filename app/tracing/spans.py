from contextlib import AbstractContextManager
from typing import Literal

from app.common import Route


def setup() -> None:
    raise NotImplementedError


def close() -> None:
    raise NotImplementedError


def trace_request(request_id: str, method: str) -> AbstractContextManager[None]:
    raise NotImplementedError


def set_status(status: int, route_template: str | None) -> None:
    raise NotImplementedError


def set_route(route: Route | Literal["blocked"]) -> None:
    raise NotImplementedError
