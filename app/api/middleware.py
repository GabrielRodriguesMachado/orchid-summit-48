from contextlib import nullcontext
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.errors import ServerErrorMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import metrics, tracing
from app.common import request_scope

_LIMIT = 16384
_TOO_LARGE = "Request body too large"


def validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    return JSONResponse(
        {"detail": [{"field": ".".join(map(str, error["loc"])), "error": error["msg"]} for error in exc.errors()]}, 422
    )


class RequestMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = ServerErrorMiddleware(app)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        method = scope["method"]
        trace = not (method == "GET" and scope["path"] in ("/health", "/metrics/prometheus"))
        size = 0

        async def limited() -> Message:
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > _LIMIT:
                raise HTTPException(413, _TOO_LARGE)
            return message

        async def respond(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Request-Id"] = request_id
                status = message["status"]
                if trace:
                    tracing.set_status(status, getattr(scope.get("route"), "path", None))
                metrics.observe_http(status)
            await send(message)

        with request_scope(request_id), tracing.trace_request(request_id, method) if trace else nullcontext():
            if int(Headers(scope=scope).get("content-length", "0")) > _LIMIT:
                await JSONResponse({"detail": _TOO_LARGE}, 413)(scope, receive, respond)
                return
            await self.app(scope, limited, respond)
