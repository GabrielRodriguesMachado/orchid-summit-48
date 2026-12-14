# S22 — Tracing

## Purpose

An operator of the system follows one request from the HTTP call to each graph node, model call and tool call, with durations, the route, the model names and the token counts, in any OpenTelemetry backend. A trace never holds message text or personal data. Without `OTEL_EXPORTER_OTLP_ENDPOINT`, the package creates no exporter and adds no span.

## Owned files

- `app/tracing/`
- `tests/tracing/`

## Requirements

### Setup

- **REQ-S22-01** At import, the package registers one `ContextVar` with `register_configure_hook(variable, inheritable=True)`, and creates no provider, no exporter and no connection.
- **REQ-S22-02** When `otel_exporter_otlp_endpoint` is empty, `setup()` creates nothing, and `trace_request`, `set_status` and `set_route` create no span and raise nothing.
- **REQ-S22-03** When it is set, `setup()` creates one `TracerProvider` with the resource `service.name` = `SERVICE_NAME` and one `BatchSpanProcessor(OTLPSpanExporter(endpoint=<endpoint without a final "/"> + "/v1/traces", timeout=OTLP_TIMEOUT_SECONDS))`. A second call creates nothing new. The package never calls `trace.set_tracer_provider`.
- **REQ-S22-04** `close()` shuts the provider down, which exports the spans that wait, and forgets it, so a later `setup()` creates a new one. Without a provider, `close()` does nothing.
- **REQ-S22-05** When the exporter cannot reach the endpoint, every request still succeeds: the export runs in the thread of the processor, and `close()` returns within `OTLP_TIMEOUT_SECONDS` plus one second.

### Spans

- **REQ-S22-06** With a provider, `with trace_request(request_id, method):` starts the span `request` with `request_id`, `http.request.method` and `http.route` = `UNMATCHED_ROUTE`, puts a new handler in the variable, and, at the end of the block, resets the variable and ends the span. When the block raises, the span gets the status `ERROR` and `error.type`, the class name, and the exception propagates.
- **REQ-S22-07** Inside the block, `set_status(status, route_template)` sets `http.response.status_code`, and sets `http.route` to `route_template`, or to `UNMATCHED_ROUTE` when it is `None`; `set_route(route)` sets `getnet.route` on the request span; the last call wins. Outside a block, both do nothing.
- **REQ-S22-14** No span holds the path of the HTTP request: the package receives only the route template of the matched route, such as `/metrics/requests/{request_id}`, or `None`. So a personal data value written in a path never reaches a trace.
- **REQ-S22-08** A chain run whose `name` equals `metadata["langgraph_node"]` and whose `langgraph_checkpoint_ns` has no `|` gets the span `node <name>` with `getnet.node` = name. Its parent is the span of the nearest ancestor run that has a span, or the request span.
- **REQ-S22-09** Each chat model call gets the span `chat_model`, with the same parent rule. At its end, the span gets `gen_ai.response.model` (`response_metadata["model_name"]`, or else `["model"]`, or else `""`), `gen_ai.usage.input_tokens` and `gen_ai.usage.output_tokens` (`0` without `usage_metadata`).
- **REQ-S22-10** Each tool call gets the span `tool <tool name>` with `getnet.tool` = tool name, with the same parent rule.
- **REQ-S22-11** Every span of a request has the trace id of its request span and the attribute `request_id`.
- **REQ-S22-12** When a node ends with `langgraph.errors.GraphInterrupt`, the pause of the human service of S08, its span ends without the status `ERROR` and without `error.type`. When a node, a model call or a tool call raises another exception, its span gets the status `ERROR` and `error.type`, ends, and holds no event and no exception message.
- **REQ-S22-13** A span holds only the attributes of these requirements. No span name, attribute or event holds a message, a prompt, a tool argument, a tool result or a model reply.

## Interface

```python
def setup() -> None: ...
def close() -> None: ...
def trace_request(request_id: str, method: str) -> AbstractContextManager[None]: ...
def set_status(status: int, route_template: str | None) -> None: ...
def set_route(route: Route | Literal["blocked"]) -> None: ...
SERVICE_NAME = "getnet-support-agents"
UNMATCHED_ROUTE = "unmatched"
OTLP_TIMEOUT_SECONDS = 5
```

- The implementation module is `app/tracing/spans.py`. The three constants live there and are not exported. The tracer is `provider.get_tracer("app.tracing")`.
- The handler is a `langchain_core.callbacks.BaseCallbackHandler` with `on_chain_start`, `on_chain_end`, `on_chain_error`, `on_chat_model_start`, `on_llm_end`, `on_llm_error`, `on_tool_start`, `on_tool_end` and `on_tool_error`. It keeps, under one `threading.Lock`, the span of each traced `run_id` and the `parent_run_id` of each started run, and drops both at the end of the run. A child span starts with `tracer.start_span(name, context=trace.set_span_in_context(<parent span>), attributes=...)`.
- Imports: `opentelemetry.trace`, `opentelemetry.sdk.resources.Resource`, `opentelemetry.sdk.trace.TracerProvider`, `opentelemetry.sdk.trace.export.BatchSpanProcessor`, `opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter`, and from `app.common`: `get_settings` (`otel_exporter_otlp_endpoint`) and the type `Route`.
- Callers: the start of the application calls `setup()` after `get_settings()`, and the shutdown calls `close()` (S00). The middleware of S00 wraps every request except `GET /health` and `GET /metrics/prometheus` in `trace_request(<request id>, <method>)` and, when the response starts, calls `set_status(<status>, <scope["route"].path, or None when the scope has no route>)`. FastAPI sets `scope["route"]` to the matched route before the response starts. The graph of S08 calls `set_route(<route>)` where it calls `metrics.set_route(<route>)`.
- The Decisions request of the Router does not pass through the callbacks, so it has no span of its own: its time is inside the span `node route`.

## Tests

Unit tests in `tests/tracing/`, without network. A fixture replaces `OTLPSpanExporter` in `app.tracing.spans` with a function that returns one `InMemorySpanExporter` of `opentelemetry.sdk.trace.export.in_memory_span_exporter`, replaces `get_settings` with a copy whose `otel_exporter_otlp_endpoint` is `http://collector:4318/`, calls `setup()`, and calls `close()` at the end; a test reads the spans after `close()`. The graph tests build a small graph: a node `support` that runs a `create_agent` agent with the tool `get_terminal_status`, whose `scripted_model` first calls the tool and then answers, and a node `personality` that calls a `scripted_model`. The merchant's message is `My CPF is 123.456.789-09`.

- `test_req_s22_01_import_creates_nothing`: in a subprocess that imports `app.tracing` with no settings in the environment, the import works and `opentelemetry` holds no provider of the package.
- `test_req_s22_02_no_endpoint_no_spans`: with an empty endpoint, `setup()` does not call `OTLPSpanExporter`, the graph run inside `trace_request` works, and no span exists.
- `test_req_s22_03_provider_and_exporter`: the exporter receives `endpoint="http://collector:4318/v1/traces"` and `timeout=5`; the resource has `service.name`; a second `setup()` calls the exporter once in total; the global provider of `opentelemetry.trace` is not the one of the package.
- `test_req_s22_04_close_exports_and_resets`: after `close()`, the spans of one request are in the exporter; a new `setup()` creates a second exporter.
- `test_req_s22_05_unreachable_endpoint_does_not_fail`: with the real exporter and the endpoint `http://127.0.0.1:1`, a request inside `trace_request` returns its result, and `close()` returns within 6 seconds.
- `test_req_s22_06_request_span`: the span `request` has the three attributes, with `http.route` `unmatched` before `set_status`; a block that raises `RuntimeError("secret")` propagates it, and the span has `ERROR`, `error.type` `RuntimeError`, and no text `secret`.
- `test_req_s22_07_status_and_route`: `set_status(404, "/metrics/requests/{request_id}")` then `set_status(200, "/chat")` keep `200` and `/chat`; `set_status(404, None)` gives `unmatched`; `set_route("support")` twice with another value keeps the last value; outside a block they raise nothing.
- `test_req_s22_14_path_never_reaches_a_span`: a FastAPI app with the route `GET /metrics/requests/{request_id}` and a test middleware that calls `trace_request` and `set_status` as the Interface tells; the requests `/metrics/requests/123.456.789-09`, `/metrics/requests/ana@example.com` and `/x/ana@example.com` give spans whose names and attribute values hold neither `123.456.789-09` nor `ana@example.com`, with `http.route` `/metrics/requests/{request_id}`, `/metrics/requests/{request_id}` and `unmatched`; `trace_request` has no parameter for a path.
- `test_req_s22_08_node_spans`: `node support` and `node personality`, both children of `request`; a chain run of the agent inside the node has no span of its own.
- `test_req_s22_09_model_spans`: three `chat_model` spans: two children of `node support`, one of `node personality`, each with the model name and the tokens of its `AIMessage`; a message without `usage_metadata` gives `0`.
- `test_req_s22_10_tool_span`: `tool get_terminal_status`, child of `node support`.
- `test_req_s22_11_one_trace_per_request`: every span has the trace id of its request span and its `request_id`; two requests in two threads at the same time give two traces, with no span in the wrong trace.
- `test_req_s22_12_pause_ends_span_without_error`: an intentional interrupt ends the node span without errors or payload.
- `test_req_s22_12_failed_node_is_marked`: a node that raises `ValueError("CPF 123.456.789-09")` gives `ERROR` and `error.type` `ValueError`; the span has no event.
- `test_req_s22_13_no_text_in_spans`: across every span of the graph run, the names, attribute values and events hold neither `123.456.789-09`, nor `CPF`, nor the text of the tool result, nor the reply text; the attribute keys are a subset of the allowed keys.

## Acceptance

```bash
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run --env-file .env pytest -q tests/tracing tests/test_repository_rules.py
```

## Out of scope

- Traces of the evaluation runner, of the CLI commands and of the database statements.
- Sampling: every traced request is kept.
- Spans of the Decisions request of the Router and of the embeddings call of the search; their time is inside the span of their node.
- Logs and metrics over OpenTelemetry: the logs stay JSON on stdout, and the metrics stay in Prometheus (S14).

## Measured facts

- On LangGraph 1.3.0 with PostgresSaver 3.2.1, the chain error callback received 8 `GraphInterrupt` exceptions for 8 pauses.

- `opentelemetry-sdk` and `opentelemetry-exporter-otlp-proto-http` 1.46.1 (latest on PyPI), which require `opentelemetry-api` 1.46.1.
- A handler of the form of the Interface, set through a `ContextVar` registered with `register_configure_hook(variable, inheritable=True)`, gave on a graph with `create_agent` (LangGraph 1.3.0, `langchain-core` 1.9.3): `request` → `node support` → `chat_model`, `tool get_terminal_status`, `chat_model`; `request` → `node personality` → `chat_model`. The tool span and the model spans of the agent had the node span as parent through the walk of `parent_run_id`. No attribute held the merchant's text.
- `OTLPSpanExporter()` reads `OTEL_EXPORTER_OTLP_ENDPOINT` and adds `/v1/traces`; `OTLPSpanExporter(endpoint=...)` uses the given text unchanged.
- `TracerProvider.shutdown()` with `BatchSpanProcessor` took 0.005 s with a reachable endpoint, and 0.95 s with `http://127.0.0.1:1` and an exporter timeout of 2 s; the failure only logged `Failed to export spans batch`.
- FastAPI 0.166.0 with Starlette 1.10.0: in a pure ASGI middleware, `scope["route"].path` at `http.response.start` was `/metrics/requests/{request_id}` for `/metrics/requests/123.456.789-09` and for `/metrics/requests/ana@example.com`; for an unknown path the scope had no `route`.
- `jaegertracing/jaeger:2.23.0` received the spans over OTLP HTTP on port 4318; `GET /api/v3/services` on port 16686 listed `getnet-support-agents`. The API path `/api/services` answered 404.
