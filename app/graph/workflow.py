from app.common import GraphResult, RequestContext, ServiceEvent


def setup() -> None:
    raise NotImplementedError


def close() -> None:
    raise NotImplementedError


def run(message: str, context: RequestContext) -> GraphResult:
    raise NotImplementedError


def clear_history(conversation_id: str) -> None:
    raise NotImplementedError


def resume(event: ServiceEvent, context: RequestContext) -> None:
    raise NotImplementedError


def trace(conversation_id: str, request_id: str) -> list[dict[str, object]]:
    raise NotImplementedError


def transcript(conversation_id: str) -> list[dict[str, str]]:
    raise NotImplementedError
