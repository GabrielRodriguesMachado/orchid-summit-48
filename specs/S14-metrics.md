# S14 — Metrics

## Purpose

Each request leaves one row with its latency, tokens, cost, route, events and outcome, for the whole request and for each step of the graph. An analyst reads the rows by request, by conversation and by period, with latency percentiles and the rates of errors, refusals, escalations, repairs and unconfirmed answers. Prometheus reads counters, histograms and ticket gauges from `GET /metrics/prometheus`.

## Owned files

- `app/metrics/`, with `model_prices.json`
- `app/api/metrics.py`
- `tests/metrics/`, `tests/api/test_metrics.py`

## Requirements

### Collector

- **REQ-S14-01** At import, the package registers one `ContextVar` with `register_configure_hook(variable, inheritable=True)`, and creates no client and no connection. `collect(default_step)` puts a new handler in the variable, yields its `Usage`, and resets the variable when the block ends or raises. Every chat model call inside the block reaches the handler, in any package. Outside a block nothing is recorded.
- **REQ-S14-02** The step of a chat model call is the text before `:` in the first `|`-separated part of `metadata["langgraph_checkpoint_ns"]`, or `default_step` without that metadata. The call adds `input_tokens` and `output_tokens` of `message.usage_metadata`, zero without it, and the model name of `message.response_metadata`: `model_name`, or else `model`.
- **REQ-S14-03** A chain run whose `name` equals `metadata["langgraph_node"]` and whose `langgraph_checkpoint_ns` has no `|` is a node of the main graph. The latency of a step is the sum of the times of its node runs, and a node run that ends with an error counts as a node run. A step without a node run has the sum of the times of its model calls.
- **REQ-S14-04** `add_model_usage` adds one model call with the given values to the active `Usage`. `add_event` adds one to the count of the event. `set_route` sets the route; the last call wins. Without an active `collect`, the three do nothing and raise nothing.

### Cost

- **REQ-S14-05** `model_prices.json` has exactly the content of the Interface and is read once. When the model name is a key of `usd_per_call`, the cost of the call is that value. Otherwise the price is the entry of `usd_per_million_tokens` whose key is the longest prefix of the model name, and the cost is `(input_tokens * input + output_tokens * output) / 1_000_000` US dollars.
- **REQ-S14-06** When a model has no price, the cost of its step and of the request is `None`, and `save` logs the warning `metrics_price_missing` with the model name.

### Storage

- **REQ-S14-07** `save` inserts one `request_metrics` row: the given `request_id`, `conversation_id`, `kind`, `latency_ms` and `outcome`; the route of the `Usage`; `input_tokens` and `output_tokens` summed over the steps; `cost_usd`, the sum of the step costs rounded to six places, or `NULL`; `steps`, an object with one entry per step: `latency_ms`, `model_calls`, `input_tokens`, `output_tokens`, `cost_usd` and `models`, a JSON list of the model names of the step's calls, each name once, sorted; and `events`, the counts of the `Usage`. Without model calls: zero tokens, a cost of `0` and `steps` `{}`.
- **REQ-S14-08** Before the insert, `save` updates the Prometheus metrics: `getnet_chat_requests_total` by `kind`, `route` (`none` without one) and `outcome`; for the kind `chat`, `getnet_chat_latency_seconds` with `latency_ms / 1000`; `getnet_chat_events_total` by `event`, with each count; and `getnet_model_cost_usd_total` with the cost, when it is not `None`.
- **REQ-S14-21** Every cost is in US dollars, as `model_prices.json` gives it, and no function converts it to another currency. Every key that holds a cost, in a row, in `steps` and in `totals`, ends with `usd`, and the base name of the Prometheus cost metric is `getnet_model_cost_usd`, which `prometheus-client` exports as the series `getnet_model_cost_usd_total` and `getnet_model_cost_usd_created`.
- **REQ-S14-20** At import, the package creates with `.labels(...)`, at 0, the series of `getnet_chat_events_total` for each `MetricsEvent`, and the series of `getnet_chat_requests_total` with `kind` `chat`, each `outcome`, and each `route` among the ten `Route` values, `blocked` and `none`. So `rate` and `increase` count the first event of each series.
- **REQ-S14-09** `observe_http(status)` adds one to `getnet_http_responses_total` with the label `status`, the code as text.
- **REQ-S14-10** At each collection of the Prometheus registry, the gauge `getnet_open_tickets` is the number of `tickets` rows with the status `open`, and `getnet_oldest_ticket_wait_seconds` is the longest waiting time of an open ticket in seconds, `0` without one. The waiting time counts from the last message of an operator, or from `opened_at` without one, as the expiry of S16 does. The collector has a `describe` method, so registering it runs no query.

### Reading

- **REQ-S14-11** `request(request_id)` returns the row with the keys of the HTTP contract of S00, with `user_id` from `conversations`. A text that is not a UUID, or that has no row, gives `None`.
- **REQ-S14-12** `conversation(conversation_id)` returns `conversation_id`, `user_id`, `started_at`, `totals` over its rows, and `requests`, oldest first, each with `request_id`, `kind`, `route`, `created_at`, `latency_ms`, `cost_usd` and `outcome`. An unknown id or a text that is not a UUID gives `None`.
- **REQ-S14-13** `summary(start, end)` returns `start`, `end`, `totals` of the rows with `created_at` from `start` to before `end`, and `by_kind`, the `totals` of each kind that has rows. A time without a zone is UTC.
- **REQ-S14-14** `totals` has `requests`, `latency_ms`, `input_tokens`, `output_tokens`, `cost_usd` (the sum of the known costs), `unpriced_requests`, `failed_requests` (outcome `error`), `supervisor_failures` (sum of that event), `latency_ms_p50` and `latency_ms_p95` (`percentile_disc`), and `handoff_exits` (sum of `handoff_left`), and `error_rate`, `refusal_rate`, `escalation_rate`, `repair_rate`, `unconfirmed_rate`, `clarify_rate`, `partial_answer_rate`, `handoff_offer_rate` and `router_fallback_rate`: the share of rows with the outcome `error`, or with the event `refused`, `escalated`, `repaired`, `unconfirmed`, `clarified`, `partial_answer`, `handoff_offered` or `router_fallback`, rounded to four places. Without rows, the percentiles and the rates are `null` and the sums are `0`.
- **REQ-S14-15** Times are ISO texts in UTC, costs are numbers or `null`, and every result is ready for JSON.

### HTTP routes, in `app/api/metrics.py`

- **REQ-S14-16** The routes of S00 under `/metrics/requests`, `/metrics/conversations` and `/metrics/summary` need the role `analyst`; any other role gets HTTP 403. When the function returns `None`, the route answers HTTP 404 `{"detail": "Not found"}`.
- **REQ-S14-17** `GET /metrics/requests/{request_id}/trace` reads the row, then calls `auth.audit(<subject>, "analyst", "trace_read", request_id)`, then returns `{"request_id": ..., "items": graph.trace(<conversation_id of the row>, request_id)}` unchanged. It never calls `pii.restore`. An unknown request gets HTTP 404 and no audit row.
- **REQ-S14-18** `GET /metrics/summary` without `start` and `end` uses the 24 hours that end now. Without one of them, it uses `end` now, or `start` 24 hours before `end`.
- **REQ-S14-19** `GET /metrics/prometheus` answers HTTP 200 with `generate_latest(REGISTRY)` and the media type `CONTENT_TYPE_LATEST` of `prometheus_client`. When `metrics_token` is empty, it needs no header. When it is set, a request without the header `Authorization: Bearer <metrics_token>` gets HTTP 401 `{"detail": "Invalid or missing token"}` with `WWW-Authenticate: Bearer`. The route compares the token with `hmac.compare_digest` and does not accept a JWT of S11.

## Interface

Signatures of S00: `Usage`, `collect`, `add_model_usage`, `add_event`, `set_route`, `save`, `observe_http`, `request`, `conversation`, `summary`.

`app/metrics/model_prices.json`:

```json
{
  "reference_date": "2026-12-13",
  "usd_per_million_tokens": {
    "gpt-6-luna": {"input": 0.10, "output": 0.50},
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50},
    "text-embedding-3-small": {"input": 0.02, "output": 0}
  },
  "usd_per_call": {
    "tavily-search": 0.008
  }
}
```

Prometheus metrics, created at import in the default registry of `prometheus_client`. S20 reads exactly these names.

| Name in the scrape | Type | Labels | Source |
| --- | --- | --- | --- |
| `getnet_chat_requests_total` | counter | `kind`, `route`, `outcome` | `save` |
| `getnet_chat_latency_seconds` (`_bucket`, `_sum`, `_count`) | histogram, buckets `0.5, 1, 2, 4, 8, 12, 16, 20, 25, 30, 40, 60` | none | `save`, kind `chat` |
| `getnet_chat_events_total` | counter | `event`: a `MetricsEvent` | `save` |
| `getnet_model_cost_usd_total` | counter | none | `save` |
| `getnet_http_responses_total` | counter | `status` | `observe_http` |
| `getnet_open_tickets` | gauge | none | collector, at scrape |
| `getnet_oldest_ticket_wait_seconds` | gauge | none | collector, at scrape |

- Uses from `app.common`: `connection`, `get_logger`, and the types `MetricsKind`, `MetricsEvent`, `Outcome`, `Route`. From LangChain: `BaseCallbackHandler` and `langchain_core.tracers.context.register_configure_hook`. Tables of S00: `request_metrics`, `conversations`, `tickets`, `ticket_messages`.
- `app/api/metrics.py` uses `require_role` of `app.api.security`, `auth.audit`, `graph.trace` and `prometheus_client`. Its routes have per-route dependencies: `GET /metrics/prometheus` has only the check of `get_settings().metrics_token`, and no role.
- Callers: the graph sets the route, `clarify` included, adds `refused`, `escalated` (only when a ticket opens), `repaired` (once for each repair), `unconfirmed`, `clarified`, `partial_answer` and `handoff_offered`, and calls `add_model_usage("route", ...)` for the route decision only when `decision.model` is not `None`. The Router calls `add_model_usage("handoff.leave", ...)` for the exit decision of an open ticket and adds `router_fallback` when its primary Decisions request fails; it records no other usage, and the fallback chat call is counted once by the callbacks in the step `route`. `POST /chat` (S00) adds `handoff_left` when the merchant ends the human service; Knowledge calls it for each search (`knowledge.search`) and each web search (`knowledge.web_search`, model `tavily-search`); the supervisor adds `supervisor_failure` or `verdict_<next>`. `POST /chat` (S00) and the operator close route (S16) call `collect` and `save`; the middleware of S00 calls `observe_http`.

## Tests

Unit tests in `tests/metrics/`, against the Postgres of `docker compose`. Model calls use `scripted_model` with `AIMessage(usage_metadata=..., response_metadata={"model_name": ...})`. A test that writes rows creates a conversation for `unique_user_id` and deletes it at the end. Prometheus values are read with `REGISTRY.get_sample_value` before and after, as differences.

- `test_req_s14_01_calls_inside_collect_are_recorded`: a call inside `collect("api")` outside a graph is in the step `api`; a call outside `collect` is not recorded; after the block raises, a later call is not recorded; `import app.metrics` in a subprocess with no `DATABASE_URL` works.
- `test_req_s14_02_step_comes_from_graph_node`: a small graph with a node `support` that runs a `create_agent` agent with one tool, and a node `personality` that calls a model; the calls are in `support` and `personality` with their tokens and models; a message without `usage_metadata` adds a call with zero tokens. `test_req_s14_02_fallback_chat_call_counts_once`: a node `route` that calls a `scripted_model` once and calls no `add_model_usage` gives the step `route` exactly one model call with the tokens of the reply.
- `test_req_s14_03_step_latency_from_node_runs`: in the same graph, a node that runs twice has the sum of both runs; a node that raises adds the time of that run to its step; `add_model_usage("route", ..., 300)` outside a graph gives the step `route` a latency of 300.
- `test_req_s14_04_helpers_without_collect_do_nothing`: inside `collect`, `add_event("refused")` twice gives a count of 2 and `set_route` twice keeps the second; outside, the three helpers raise nothing.
- `test_req_s14_05_cost_by_tokens_and_by_call`: 1,000,000 input and output tokens of `gpt-6-luna` cost `0.60`; `gpt-6-luna-2026-09-22` uses the same price; 1,000,000 tokens of `text-embedding-3-small` cost `0.02`; two `tavily-search` calls cost `0.016`.
- `test_req_s14_06_unknown_model_has_no_cost`: the step and the request have `None`, the log has `metrics_price_missing`; counter-proof with known models.
- `test_req_s14_07_save_stores_totals_steps_route_and_events`: `request` returns the same values, and `steps[<step>]["models"]` is a list such as `["claude-haiku-5-5", "gpt-6-luna"]` for a step with three calls of two models; a request without calls is stored with zeros and `{}`; `outcome="error"` is stored.
- `test_req_s14_08_save_updates_prometheus`: the counter grows by 1 with the labels of the row; a `chat` row adds one latency observation and a `human_service` row adds none; the events counter grows by each count; the cost counter grows by the cost, and not for an unpriced row; with a `connection` that raises, `save` raises and the request counter still grew.
- `test_req_s14_09_http_status_is_counted`: `observe_http(404)` adds 1 to the label `"404"`.
- `test_req_s14_21_costs_are_in_dollars`: every cost key of `request`, `conversation`, `summary` and `steps` ends with `usd`; after one `save` with a priced call, `REGISTRY.get_sample_value("getnet_model_cost_usd_total")` is a number, the scrape text holds the series `getnet_model_cost_usd_total`, and the only metric of the registry whose base name holds `cost` is `getnet_model_cost_usd`; with `model_prices.json` read, 1,000 input tokens of `gpt-6-luna` cost `0.0001`, the dollar price without any factor.
- `test_req_s14_20_series_start_at_zero`: after `import app.metrics`, `REGISTRY.get_sample_value` returns a number, not `None`, for each `MetricsEvent` and for each of the 24 `chat` request series; in a subprocess that only imports the package, each value is `0.0`.
- `test_req_s14_10_ticket_gauges_at_scrape`: an open ticket with `opened_at` in 2020, no operator message and a merchant message of now makes the count at least 1 and the wait above the seconds since 2020; a second open ticket with `opened_at` in 2018 and an operator message of now keeps the wait below the seconds since 2019; registering the collector in a new `CollectorRegistry` with a `connection` that raises does not raise.
- `test_req_s14_11_request_row_or_none`: `request("not-a-uuid")` and an unknown UUID give `None`.
- `test_req_s14_12_conversation_totals_and_requests`: three rows give the sums and three items, oldest first.
- `test_req_s14_13_summary_counts_the_period`: rows written with `created_at` in 2020; a row inside the period counts and a row before it does not; a naive `start` is UTC.
- `test_req_s14_14_totals_have_percentiles_and_rates`: four rows with latencies 100, 200, 300 and 4000, one `error`, one `refused` and one `unconfirmed`: p50 `200`, p95 `4000`, `error_rate` `0.25`; an empty period gives `null` rates. A second set of four rows with `clarified`, `partial_answer`, `handoff_offered` and `router_fallback` once each and `handoff_left` twice gives each new rate `0.25` and `handoff_exits` `2`.
- `test_req_s14_15_results_are_json_ready`: `json.dumps` of each result works, and `created_at` ends with `+00:00`.

`tests/api/test_metrics.py`, with the functions of `app.metrics`, `auth.audit`, `graph.trace` and `verify_token` replaced by fakes:

- `test_req_s14_16_routes_need_analyst`: each route returns the fake value for an analyst; `merchant`, `operator` and `admin` get HTTP 403; a fake that returns `None` gives HTTP 404.
- `test_req_s14_17_trace_is_audited_and_not_restored`: `audit` receives the subject and the request id before `graph.trace` runs; `graph.trace` receives the conversation id of the row; the masked items return unchanged; `pii.restore` is never called; an unknown request gets HTTP 404 and no `audit` call.
- `test_req_s14_18_summary_defaults_to_last_24_hours`: without parameters, with only `end`, and with only `start`.
- `test_req_s14_19_prometheus_token`: with `metrics_token` empty, HTTP 200 without a header, the content type `CONTENT_TYPE_LATEST`, and a body with `getnet_http_responses_total`. With `metrics_token` set to a test value: no header, another value and a valid analyst JWT each get HTTP 401 with `WWW-Authenticate: Bearer`; the right value gets HTTP 200.

## Acceptance

```bash
docker compose up -d --wait db
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run --env-file .env pytest -q tests/metrics tests/api/test_metrics.py tests/test_repository_rules.py
```

## Out of scope

- A retention rule of its own: the rows go with their conversation (S13).
- Metrics of a request refused before its conversation exists; the HTTP counter still counts it.
- A lower price for cached input tokens, and the cost of the ingestion.
- Several server processes: the Prometheus values belong to one process.
- The dashboards and alerts, which belong to S20.
- A token for `GET /metrics/prometheus` other than `METRICS_TOKEN`, and its rotation. Without it, the route is open; Compose publishes the application only on `127.0.0.1:8000`, and in production the route is reachable only from the internal network.

## Measured facts

- `langchain-core` 1.9.3 and `langgraph` 1.3.0: a handler set through a `ContextVar` registered with `register_configure_hook(variable, inheritable=True)` received every model call of the graph without a change in the other packages.
- For a call of an agent inside the node `support`, `langgraph_checkpoint_ns` was `support:<id>|model:<id>`. A call outside a graph had no `langgraph` metadata.
- The sum of the node latencies was within 15 ms of the whole graph run, 18,033 against 18,046 ms in one case.
- The Decisions request of the Router does not reach the callbacks; its result has `usage.input_tokens` and `usage.output_tokens`.
- A `ChatAnthropic` call was recorded with the model name `claude-haiku-5-5`, an OpenAI call with `gpt-6-luna`.
- Prices on the provider pages: `gpt-6-luna` and `claude-haiku-5-5` 0.10 USD per million input tokens and 0.50 per million output tokens; `text-embedding-3-small` 0.02; one basic Tavily search 0.008.
- `prometheus-client` 0.26.0: a `Counter` named `getnet_chat_requests` appears as `getnet_chat_requests_total`; `CONTENT_TYPE_LATEST` is `text/plain; version=1.0.0; charset=utf-8`; Prometheus 3.17.0 scraped that format.
- A custom collector registered without `describe` is collected once at registration; with `describe` it is collected only at scrape.
- 255 requests of an evaluation run: median cost 0.0011 USD.
