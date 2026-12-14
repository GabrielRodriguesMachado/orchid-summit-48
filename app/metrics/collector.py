from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter
from typing import Literal
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langchain_core.tracers.context import register_configure_hook

from app.common import MetricsEvent, ModelUsage, Route


@dataclass
class Usage:
    calls: dict[str, list[ModelUsage]] = field(default_factory=lambda: defaultdict(list))
    node_ms: Counter[str] = field(default_factory=Counter)
    events: Counter[MetricsEvent] = field(default_factory=Counter)
    route: Route | Literal["blocked"] | None = None


class _Handler(BaseCallbackHandler):
    def __init__(self, default_step: str):
        self.default_step = default_step
        self.usage = Usage()
        self.starts: dict[UUID, tuple[str, float]] = {}

    def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kwargs):
        namespace = (metadata or {}).get("langgraph_checkpoint_ns", "")
        step = namespace.partition("|")[0].partition(":")[0] or self.default_step
        self.starts[run_id] = step, perf_counter()

    def on_llm_end(self, response: LLMResult, *, run_id, **kwargs):
        generation = response.generations[0][0]
        if not isinstance(generation, ChatGeneration):
            return
        step, start = self.starts.pop(run_id)
        message = generation.message
        tokens = message.usage_metadata if isinstance(message, AIMessage) else None
        metadata = message.response_metadata
        self.usage.calls[step].append(
            ModelUsage(
                metadata.get("model_name") or metadata.get("model", ""),
                tokens["input_tokens"] if tokens else 0,
                tokens["output_tokens"] if tokens else 0,
                round((perf_counter() - start) * 1000),
            )
        )

    def on_chain_start(self, serialized, inputs, *, run_id, metadata=None, name=None, **kwargs):
        if (
            name
            and metadata
            and name == metadata.get("langgraph_node")
            and "|" not in metadata.get("langgraph_checkpoint_ns", "")
        ):
            self.starts[run_id] = name, perf_counter()

    def on_chain_end(self, outputs, *, run_id, **kwargs):
        if node := self.starts.pop(run_id, None):
            step, start = node
            self.usage.node_ms[step] += round((perf_counter() - start) * 1000)

    def on_chain_error(self, error, *, run_id, **kwargs):
        self.on_chain_end(None, run_id=run_id)


_active = ContextVar[_Handler | None]("metrics", default=None)
register_configure_hook(_active, inheritable=True)


@contextmanager
def collect(default_step: str) -> Iterator[Usage]:
    handler = _Handler(default_step)
    token = _active.set(handler)
    try:
        yield handler.usage
    finally:
        _active.reset(token)


def add_model_usage(step: str, model: str, input_tokens: int, output_tokens: int, latency_ms: int) -> None:
    if handler := _active.get():
        handler.usage.calls[step].append(ModelUsage(model, input_tokens, output_tokens, latency_ms))


def add_event(event: MetricsEvent) -> None:
    if handler := _active.get():
        handler.usage.events[event] += 1


def set_route(route: Route | Literal["blocked"]) -> None:
    if handler := _active.get():
        handler.usage.route = route
