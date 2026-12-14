from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from contextvars import ContextVar
from threading import Lock
from typing import Literal
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langchain_core.tracers.context import register_configure_hook
from langgraph.errors import GraphInterrupt
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.common import Route, get_settings

SERVICE_NAME = "getnet-support-agents"
UNMATCHED_ROUTE = "unmatched"
OTLP_TIMEOUT_SECONDS = 5

_provider: TracerProvider | None = None


def setup() -> None:
    global _provider
    if _provider is not None:
        return
    endpoint = get_settings().otel_exporter_otlp_endpoint
    if endpoint:
        exporter = OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces", timeout=OTLP_TIMEOUT_SECONDS)
        provider = TracerProvider(resource=Resource.create({"service.name": SERVICE_NAME}))
        provider.add_span_processor(BatchSpanProcessor(exporter))
        _provider = provider


def close() -> None:
    global _provider
    if _provider is not None:
        _provider.shutdown()
        _provider = None


def _mark_error(span: trace.Span, error: BaseException) -> None:
    span.set_status(trace.StatusCode.ERROR)
    span.set_attribute("error.type", type(error).__name__)


class _Handler(BaseCallbackHandler):
    def __init__(self, tracer: trace.Tracer, request_id: str, request: trace.Span):
        self.tracer = tracer
        self.request_id = request_id
        self.request = request
        self.lock = Lock()
        self.parents: dict[UUID, UUID | None] = {}
        self.spans: dict[UUID, trace.Span] = {}

    def _start(
        self, run_id: UUID, parent: UUID | None, name: str | None, attributes: dict[str, str] | None = None
    ) -> None:
        with self.lock:
            self.parents[run_id] = parent
            if name is None:
                return
            while parent is not None and parent not in self.spans:
                parent = self.parents.get(parent)
            ancestor = self.request if parent is None else self.spans[parent]
            self.spans[run_id] = self.tracer.start_span(
                name,
                context=trace.set_span_in_context(ancestor),
                attributes={"request_id": self.request_id, **(attributes or {})},
            )

    def _end(
        self, run_id: UUID, error: BaseException | None = None, *, attributes: dict[str, str | int] | None = None
    ) -> None:
        with self.lock:
            self.parents.pop(run_id, None)
            span = self.spans.pop(run_id, None)
        if span is not None:
            if attributes:
                span.set_attributes(attributes)
            if error is not None:
                _mark_error(span, error)
            span.end()

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, metadata=None, **kwargs):
        name = kwargs.get("name")
        if (
            name
            and metadata
            and name == metadata.get("langgraph_node")
            and "|" not in metadata.get("langgraph_checkpoint_ns", "")
        ):
            self._start(run_id, parent_run_id, f"node {name}", {"getnet.node": name})
        else:
            self._start(run_id, parent_run_id, None)

    def on_chain_end(self, outputs, *, run_id, **kwargs):
        self._end(run_id)

    def on_chain_error(self, error, *, run_id, **kwargs):
        self._end(run_id, None if isinstance(error, GraphInterrupt) else error)

    def on_chat_model_start(self, serialized, messages, *, run_id, parent_run_id=None, **kwargs):
        self._start(run_id, parent_run_id, "chat_model")

    def on_llm_end(self, response: LLMResult, *, run_id, **kwargs):
        generation = response.generations[0][0]
        message = generation.message if isinstance(generation, ChatGeneration) else None
        metadata = message.response_metadata if message else {}
        usage = message.usage_metadata if isinstance(message, AIMessage) else None
        self._end(
            run_id,
            attributes={
                "gen_ai.response.model": metadata.get("model_name") or metadata.get("model") or "",
                "gen_ai.usage.input_tokens": usage["input_tokens"] if usage else 0,
                "gen_ai.usage.output_tokens": usage["output_tokens"] if usage else 0,
            },
        )

    def on_llm_error(self, error, *, run_id, **kwargs):
        self._end(run_id, error)

    def on_tool_start(self, serialized, input_str, *, run_id, parent_run_id=None, **kwargs):
        name = serialized["name"]
        self._start(run_id, parent_run_id, f"tool {name}", {"getnet.tool": name})

    def on_tool_end(self, output, *, run_id, **kwargs):
        self._end(run_id)

    def on_tool_error(self, error, *, run_id, **kwargs):
        self._end(run_id, error)


_handler = ContextVar[_Handler | None]("tracing_handler", default=None)
register_configure_hook(_handler, inheritable=True)


def trace_request(request_id: str, method: str) -> AbstractContextManager[None]:
    if _provider is None:
        return nullcontext()
    return _request(_provider.get_tracer("app.tracing"), request_id, method)


@contextmanager
def _request(tracer: trace.Tracer, request_id: str, method: str) -> Iterator[None]:
    span = tracer.start_span(
        "request",
        context=Context(),
        attributes={
            "request_id": request_id,
            "http.request.method": method,
            "http.route": UNMATCHED_ROUTE,
        },
    )
    token = _handler.set(_Handler(tracer, request_id, span))
    try:
        yield
    except BaseException as error:
        _mark_error(span, error)
        raise
    finally:
        _handler.reset(token)
        span.end()


def set_status(status: int, route_template: str | None) -> None:
    if handler := _handler.get():
        handler.request.set_attribute("http.response.status_code", status)
        handler.request.set_attribute("http.route", route_template if route_template is not None else UNMATCHED_ROUTE)


def set_route(route: Route | Literal["blocked"]) -> None:
    if handler := _handler.get():
        handler.request.set_attribute("getnet.route", route)
