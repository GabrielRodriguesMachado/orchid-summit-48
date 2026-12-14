import inspect
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from time import monotonic
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.types import interrupt
from opentelemetry import trace
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app import tracing
from app.tracing import spans

MESSAGE = "My CPF is 123.456.789-09"
TOOL = "tool get_terminal_status"


def configure(monkeypatch, endpoint):
    settings = replace(spans.get_settings(), otel_exporter_otlp_endpoint=endpoint)
    monkeypatch.setattr(spans, "get_settings", lambda: settings)


@pytest.fixture
def exporter(monkeypatch):
    configure(monkeypatch, "http://collector:4318/")
    memory = InMemorySpanExporter()
    monkeypatch.setattr(spans, "OTLPSpanExporter", Mock(return_value=memory))
    tracing.setup()
    yield memory
    tracing.close()


@tool
def get_terminal_status(identifier: str):
    """Read the terminal status."""
    return "terminal online"


@pytest.fixture
def run_graph(scripted_model):
    def run():
        agent = create_agent(
            scripted_model(
                [
                    AIMessage(
                        content="",
                        tool_calls=[{"name": "get_terminal_status", "args": {"identifier": MESSAGE}, "id": "call"}],
                        response_metadata={"model_name": "first", "model": "ignored"},
                        usage_metadata={"input_tokens": 3, "output_tokens": 2, "total_tokens": 5},
                    ),
                    AIMessage(
                        content="agent reply",
                        response_metadata={"model": "second"},
                        usage_metadata={"input_tokens": 8, "output_tokens": 1, "total_tokens": 9},
                    ),
                ]
            ),
            tools=[get_terminal_status],
            system_prompt="private instruction",
        )
        voice = scripted_model([AIMessage(content="final reply")])

        def support(state):
            return agent.invoke(state)

        def personality(state):
            return {"messages": [voice.invoke(state["messages"])]}

        graph = StateGraph(MessagesState)
        graph.add_sequence([support, personality])
        graph.add_edge(START, "support")
        result = graph.compile().invoke({"messages": [HumanMessage(content=MESSAGE)]})
        assert result["messages"][-1].text == "final reply"

    return run


@pytest.fixture
def finished(exporter, run_graph):
    with tracing.trace_request("one", "POST"):
        run_graph()
    tracing.close()
    return exporter.get_finished_spans()


def test_req_s22_01_import_creates_nothing():
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
from opentelemetry import trace
from unittest.mock import patch
before = trace.get_tracer_provider()
with patch("opentelemetry.sdk.trace.TracerProvider") as provider, patch("opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter") as exporter:
    import app.tracing
    provider.assert_not_called()
    exporter.assert_not_called()
assert trace.get_tracer_provider() is before
""",
        ],
        env={},
        check=True,
    )


def test_req_s22_02_no_endpoint_no_spans(monkeypatch, run_graph):
    configure(monkeypatch, "")
    factory = Mock()
    monkeypatch.setattr(spans, "OTLPSpanExporter", factory)
    monkeypatch.setattr(spans, "TracerProvider", Mock())
    tracing.setup()
    with tracing.trace_request("one", "POST"):
        assert spans._handler.get() is None
        tracing.set_status(200, "/chat")
        tracing.set_route("support")
        run_graph()
    tracing.close()
    factory.assert_not_called()
    spans.TracerProvider.assert_not_called()


def test_req_s22_03_provider_and_exporter(exporter):
    tracing.setup()
    spans.OTLPSpanExporter.assert_called_once_with(endpoint="http://collector:4318/v1/traces", timeout=5)
    assert spans._provider is not trace.get_tracer_provider()
    assert spans._provider.resource.attributes["service.name"] == "getnet-support-agents"


def test_req_s22_04_close_exports_and_resets(exporter):
    with tracing.trace_request("one", "GET"):
        pass
    tracing.close()
    assert [s.name for s in exporter.get_finished_spans()] == ["request"]
    spans.OTLPSpanExporter.return_value = InMemorySpanExporter()
    tracing.setup()
    assert spans.OTLPSpanExporter.call_count == 2


def test_req_s22_05_unreachable_endpoint_does_not_fail(monkeypatch):
    configure(monkeypatch, "http://127.0.0.1:1")
    tracing.setup()

    def request():
        with tracing.trace_request("one", "POST"):
            return 42

    assert request() == 42
    start = monotonic()
    tracing.close()
    assert monotonic() - start <= 6


def assert_failure(span, error):
    assert span.status.status_code == trace.StatusCode.ERROR
    assert span.status.description is None
    assert span.attributes["error.type"] == error
    assert not span.events
    assert "secret" not in span.to_json()
    assert "CPF" not in span.to_json()
    assert "123.456.789-09" not in span.to_json()


def test_req_s22_06_request_span(exporter):
    with pytest.raises(RuntimeError, match="secret"), tracing.trace_request("one", "POST"):
        raise RuntimeError("secret")
    assert spans._handler.get() is None
    tracing.close()
    (span,) = exporter.get_finished_spans()
    assert span.name == "request"
    assert span.attributes == {
        "request_id": "one",
        "http.request.method": "POST",
        "http.route": "unmatched",
        "error.type": "RuntimeError",
    }
    assert_failure(span, "RuntimeError")


def test_req_s22_07_status_and_route(exporter):
    with tracing.trace_request("one", "POST"):
        tracing.set_status(404, "/metrics/requests/{request_id}")
        tracing.set_status(200, "/chat")
        tracing.set_route("support")
        tracing.set_route("blocked")
    with tracing.trace_request("two", "GET"):
        tracing.set_status(200, "/chat")
        tracing.set_status(404, None)
    tracing.set_status(500, None)
    tracing.set_route("support")
    tracing.close()
    one, two = exporter.get_finished_spans()
    assert one.attributes["http.response.status_code"] == 200
    assert one.attributes["http.route"] == "/chat"
    assert one.attributes["getnet.route"] == "blocked"
    assert two.attributes["http.route"] == "unmatched"
    assert two.attributes["http.response.status_code"] == 404
    assert "getnet.route" not in two.attributes


def test_req_s22_14_path_never_reaches_a_span(exporter):
    assert list(inspect.signature(tracing.trace_request).parameters) == ["request_id", "method"]
    app = FastAPI()
    template = "/metrics/requests/{request_id}"
    app.get(template)(lambda request_id: {})

    def trace_response(app):
        def dispatch(scope, receive, send):
            def respond(message):
                if message["type"] == "http.response.start":
                    with tracing.trace_request("one", scope["method"]):
                        tracing.set_status(message["status"], getattr(scope.get("route"), "path", None))
                return send(message)

            return app(scope, receive, respond)

        return dispatch

    app.add_middleware(trace_response)
    with TestClient(app) as client:
        for path, status in [
            ("/metrics/requests/123.456.789-09", 200),
            ("/metrics/requests/ana@example.com", 200),
            ("/x/ana@example.com", 404),
        ]:
            assert client.get(path).status_code == status
    tracing.close()
    requests = exporter.get_finished_spans()
    assert [s.attributes["http.route"] for s in requests] == [template, template, "unmatched"]
    for span in requests:
        assert "123.456.789-09" not in span.to_json()
        assert "ana@example.com" not in span.to_json()


def children(finished, parent):
    (root,) = [s for s in finished if s.name == parent]
    return [s for s in finished if s.parent and s.parent.span_id == root.context.span_id]


def test_req_s22_08_node_spans(finished):
    assert Counter(s.name for s in finished) == Counter(
        ["request", "node support", "node personality", TOOL] + ["chat_model"] * 3
    )
    assert {s.name: s.attributes["getnet.node"] for s in children(finished, "request")} == {
        "node support": "support",
        "node personality": "personality",
    }


def test_req_s22_09_model_spans(finished):
    def models(node):
        return sorted(
            (
                s.attributes["gen_ai.response.model"],
                s.attributes["gen_ai.usage.input_tokens"],
                s.attributes["gen_ai.usage.output_tokens"],
            )
            for s in children(finished, node)
            if s.name == "chat_model"
        )

    assert models("node support") == [("first", 3, 2), ("second", 8, 1)]
    assert models("node personality") == [("", 0, 0)]


def test_req_s22_10_tool_span(finished):
    (tool_span,) = [s for s in children(finished, "node support") if s.name == TOOL]
    assert tool_span.attributes["getnet.tool"] == "get_terminal_status"


def test_req_s22_11_one_trace_per_request(exporter, run_graph):
    barrier = Barrier(2)
    ambient = trace.NonRecordingSpan(trace.SpanContext(1, 2, False, trace.TraceFlags.SAMPLED))

    def run(request_id):
        with trace.use_span(ambient), tracing.trace_request(request_id, "POST"):
            barrier.wait(timeout=5)
            run_graph()

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(run, ["one", "two"]))
    tracing.close()
    finished = exporter.get_finished_spans()
    roots = {s.attributes["request_id"]: s.context.trace_id for s in finished if s.name == "request"}
    assert set(roots) == {"one", "two"}
    assert len(set(roots.values())) == 2
    assert 1 not in roots.values()
    assert Counter(s.attributes["request_id"] for s in finished) == {"one": 7, "two": 7}
    for span in finished:
        assert span.context.trace_id == roots[span.attributes["request_id"]]


def run_node(node):
    graph = StateGraph(MessagesState)
    graph.add_node("support", node)
    graph.add_edge(START, "support")
    with tracing.trace_request("one", "POST"):
        return graph.compile().invoke({"messages": [HumanMessage(content=MESSAGE)]})


def test_req_s22_12_pause_ends_span_without_error(exporter):
    result = run_node(lambda state: interrupt(MESSAGE))
    assert result["__interrupt__"]
    tracing.close()
    (node,) = children(exporter.get_finished_spans(), "request")
    assert node.name == "node support"
    assert node.status.status_code != trace.StatusCode.ERROR
    assert "error.type" not in node.attributes
    assert not node.events
    assert "CPF" not in node.to_json()


def test_req_s22_12_failed_node_is_marked(exporter):
    def fail(state):
        raise ValueError("CPF 123.456.789-09")

    with pytest.raises(ValueError):
        run_node(fail)
    tracing.close()
    (node,) = children(exporter.get_finished_spans(), "request")
    assert node.name == "node support"
    assert_failure(node, "ValueError")


def test_req_s22_12_failed_calls_are_marked(exporter, scripted_model):
    @tool
    def fail():
        """Raise a tool error."""
        raise ValueError("secret")

    with tracing.trace_request("one", "POST"):
        with pytest.raises(ValueError):
            fail.invoke({})
        with pytest.raises(StopIteration):
            scripted_model([]).invoke(MESSAGE)
    tracing.close()
    calls = {s.name: s for s in children(exporter.get_finished_spans(), "request")}
    assert_failure(calls["tool fail"], "ValueError")
    assert_failure(calls["chat_model"], "StopIteration")


def test_req_s22_13_no_text_in_spans(finished):
    allowed = {
        "request_id",
        "http.request.method",
        "http.route",
        "getnet.node",
        "getnet.tool",
        "gen_ai.response.model",
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
    }
    assert len(finished) == 7
    for span in finished:
        assert span.attributes.keys() <= allowed
        assert not span.events
        for text in ("123.456.789-09", "CPF", "terminal online", "reply", "private instruction"):
            assert text not in span.to_json()
