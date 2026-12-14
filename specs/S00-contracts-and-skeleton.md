# S00 — Contracts and skeleton

## Purpose

Every spec gets one place for the names that two or more specs use: types, public signatures, settings, the database schema, fixed texts and the HTTP contract. A merchant gets `POST /chat` and `GET /chat/pending` in their final form, with a request id in every response and every log line. An operator of the system gets `GET /health`, the commands of `app/cli.py` and the repository tests, which keep the code rules and prove that every requirement of every spec has a test.

## Owned files

- `pyproject.toml`, `uv.lock`, `.python-version`, `.gitignore`, `.env.example`
- `docker-compose.yml`: the `db` service and its volume only
- `db/migrations/0001_schema.sql`, `db/migrations/0002_rag_language.sql`, `db/migrations/0003_ticket_briefing.sql`, `db/migrations/0004_merchant_handoff.sql`
- `app/__init__.py`, `app/main.py`, `app/cli.py`, `app/common/`
- `app/api/__init__.py`, `app/api/chat.py`, `app/api/health.py`, `app/api/security.py`, `app/api/middleware.py`
- Stubs only: `app/api/operator.py`, `app/api/metrics.py`, `app/api/admin.py`, `evaluation/__init__.py`, and the `__init__.py` and the implementation module of every package of the package table
- `tests/conftest.py`, `tests/test_repository_rules.py`, `tests/test_requirements.py`, `tests/test_cli.py`, `tests/common/`, `tests/api/test_chat.py`, `tests/api/test_health.py`, `tests/api/test_security.py`, `tests/api/test_middleware.py`, `tests/api/test_lifespan.py`

Each stub belongs to the spec of the package table, which replaces it. The other files of this list stay frozen: a change to one of them is a change of this spec.

## Requirements

### Tooling, settings and database

- **REQ-S00-01** Every dependency of `pyproject.toml`, in the project and in the `dev` group, has an exact version with `==`.
- **REQ-S00-02** `pyproject.toml` holds the two import contracts of the Interface, and every package under `app/` is in exactly one layer.
- **REQ-S00-03** When `DATABASE_URL`, `PII_ENCRYPTION_KEY` or `AUTH_PUBLIC_KEY` is missing or empty, `get_settings` raises an error that names the variable.
- **REQ-S00-04** When a setting is invalid, `get_settings` raises an error that names the variable and the rule, and never a value. Invalid means: a `PII_ENCRYPTION_KEY` that `Fernet` rejects; an `AUTH_PUBLIC_KEY` whose URL-safe base64 does not decode to 32 bytes; a number setting that is not a number or is not above zero; a `HISTORY_MAX_MESSAGES` below 4; a `RAG_MIN_RELEVANCE` above 1.
- **REQ-S00-60** The `repr` of `Settings` holds no value of `pii_encryption_key`, `metrics_token` and `database_url`: these fields hold a key, a token or a password, and they are declared with `repr=False`.
- **REQ-S00-05** When an optional variable is not set, `get_settings` uses the default of the settings table. It does not read `OPENAI_API_KEY`, `TAVILY_API_KEY` or `ANTHROPIC_API_KEY`, and it caches its result.
- **REQ-S00-06** `connection()` yields a connection of one process-wide pool with at most `database_pool_size` connections. When the block ends, it commits. When the block raises, it rolls back. `close_pool()` closes the pool, and the next `connection()` opens a new one.
- **REQ-S00-07** `migrate()` creates `schema_migrations` when it is missing, applies each file `NNNN_<name>.sql` of the directory that has no row there, in name order, each one in a transaction that also inserts its version (the file name without `.sql`), and returns the applied versions. A second run applies nothing. When a file fails, its transaction is rolled back, the error is raised, and the files before it stay applied.
- **REQ-S00-08** When two `migrate()` calls run at the same time, each file is applied once: the function holds one session advisory lock while it works.
- **REQ-S00-09** After `migrate()`, the database has the 16 tables of the migration files, next to `schema_migrations`. When a conversation is deleted, its tickets, ticket messages and metrics rows are deleted. A conversation accepts a second ticket only after the first one is `closed`. `pending_actions` accepts one row for each merchant, and `service_requests` one row for each `action_id`.
- **REQ-S00-59** When a database has `0001_schema.sql` applied and holds rows in `rag_chunks` and `tickets`, the statements of `0002_rag_language.sql` and then of `0003_ticket_briefing.sql` run without an error and keep the rows: each chunk gets `config` `portuguese` and the same `lexemes`, and each ticket gets a null `briefing`. Then the statement of `0004_merchant_handoff.sql` runs: an open ticket with the trigger `supervisor` that existed before can still close, and a new open ticket with that trigger is rejected.
- **REQ-S00-10** `.env.example` has every variable of the settings table, with the default of each optional setting and no secret value. `PII_ENCRYPTION_KEY`, `AUTH_PRIVATE_KEY`, `AUTH_PUBLIC_KEY` and `METRICS_TOKEN` appear only in a comment that names the command `python -m app.cli keys`. `ANTHROPIC_API_KEY` and the two LangSmith names are commented out.
- **REQ-S00-11** `docker-compose.yml` has the top-level `name: getnet-support-agents` and the service `db`: image `pgvector/pgvector:0.8.7-pg17`; command `postgres -c max_connections=200`; user, password and database `getnet`; port `127.0.0.1:5433:5432`; the named volume `db-data` at `/var/lib/postgresql/data`; health check `pg_isready -h 127.0.0.1 -U getnet -d getnet` with `interval: 1s`, `timeout: 3s`, `retries: 30`. No file is mounted into the service.

### Logs, time and tool failures

- **REQ-S00-12** After `configure_logging()`, each log record at level `INFO` or above is one JSON line on stdout with `timestamp`, `level`, `logger`, `event`, `request_id` and every key of `extra`. `request_id` is the id bound by `request_scope`; without one, the value of `extra`; without both, `null`.
- **REQ-S00-13** Inside `with request_scope(request_id)`, `current_request_id()` returns that id, also in a thread that received the context. Outside the block it returns `None`.
- **REQ-S00-14** `local_now()` returns the current time in the zone of the constant `TIMEZONE`, and `local_today()` its date. No setting changes the zone. Stored instants are UTC: `datetime.now(UTC)`.
- **REQ-S00-15** `guard_prompt(prompt)` returns the prompt without a change and keeps its text in the memory of the process, once for each text. `leaked(text)` is true when the text holds 12 consecutive words of a kept prompt, and false otherwise. The comparison ignores letter case and reads each run of white space as one space.
- **REQ-S00-16** `tool_failure(tool, error, request_id)` logs the warning `tool_failed` with `tool` and `error_type`, the class name of the error, and returns `ToolException(TOOL_FAILED.format(tool=tool))`. The log and the text never hold the message of the error.

### Every HTTP request

- **REQ-S00-17** For each HTTP request, the middleware creates a UUID4, runs the request inside `request_scope` with it, and adds the header `X-Request-Id` to the response, whatever its status. Except for `GET /health` and `GET /metrics/prometheus`, the request runs inside `tracing.trace_request(<request id>, <method>)`, and, when the response starts, the middleware calls `tracing.set_status(<status>, <route template>)`, where the route template is `scope["route"].path` of the route that FastAPI matched, or `None` when the scope has no `route`. The middleware never gives the path of the request to `tracing`.
- **REQ-S00-18** When the header `Content-Length` is above 16384, or the received body passes 16384 bytes, the response is HTTP 413 `{"detail": "Request body too large"}`. The declared size is checked before the token.
- **REQ-S00-19** When a request fails validation, the response is HTTP 422 `{"detail": [{"field": <the location, joined with dots>, "error": <the message>}]}`. The body never holds an input value.
- **REQ-S00-20** For each response, the middleware calls `metrics.observe_http(<status>)` once.
- **REQ-S00-21** When the header `Authorization: Bearer <token>` is missing, has another scheme, or `auth.verify_token` raises `auth.InvalidToken`, a route that needs a role answers HTTP 401 `{"detail": "Invalid or missing token"}` with `WWW-Authenticate: Bearer`.
- **REQ-S00-22** When the role of a valid token is not one of the roles of the route, the route answers HTTP 403 `{"detail": "Role not allowed"}`. Otherwise the handler receives the `Principal`. No setting turns authentication off.

### `POST /chat`

- **REQ-S00-23** When the subject of the token differs from `user_id`, the response is HTTP 403 `{"detail": "Token does not match user_id"}`, and the account is not read.
- **REQ-S00-24** `message` is stripped of white space at both ends. When the result has no character or more than 4000 characters, the response is HTTP 422, and no step from REQ-S00-25 on runs. Every later step receives the stripped message.
- **REQ-S00-25** When `accounts.user_exists(user_id)` is false, the response is HTTP 404 `{"detail": "Unknown user_id"}`, and no later step runs.
- **REQ-S00-26** When `gate.check_rate(user_id)` returns a number above zero, the response is HTTP 429 `{"detail": "Rate limit exceeded"}` with `Retry-After: <that number>`, and no later step runs.
- **REQ-S00-27** When the request has the header `Idempotency-Key` (1 to 64 characters), the route calls `gate.replay(user_id, key, body_hash)` before the turn and `gate.claim(user_id, key, body_hash)` as the first step inside the turn. `body_hash` is the SHA-256 hexadecimal digest of `ChatRequest.model_dump_json()`. When `replay` or `claim` returns a stored response, the route answers HTTP 200 with it, its `response` text restored by `pii.restore`, and the header `Idempotent-Replay: true`. No other step runs, and no metrics row is written.
- **REQ-S00-28** When `gate.replay` or `gate.claim` raises `gate.KeyConflict`, the response is HTTP 422 in the format of REQ-S00-19, with the field `header.idempotency-key` and the error `Key was used with another request body`.
- **REQ-S00-29** When the request has the header and `claim` returned `None`, the route calls `gate.remember(user_id, key, body_hash, <the response fields, with the text before pii.restore>)` after the response is built and before `pii.restore`. Without the header, `replay`, `claim` and `remember` are not called.
- **REQ-S00-58** When `gate.claim` raises `gate.Unfinished`, the response is HTTP 409 `{"detail": "Idempotency-Key was used by a request that did not finish. Send the message again with a new key."}`, and no other step runs. While the row of the key exists, for 24 hours, a key never runs a request twice: the first try may have stored an effect before it failed, so a second run with the same key could repeat that effect or answer another moment of the conversation. The client decides to send the message again with a new key.
- **REQ-S00-30** `gate.claim` and every step from REQ-S00-31 to REQ-S00-38 run inside `gate.run_in_turn(user_id, ...)`, in one thread. When it raises `gate.Busy`: HTTP 503 `{"detail": "A previous message is still being processed"}` with `Retry-After: 5`. When `run_in_turn`, `check_rate`, `replay` or `claim` raises `gate.Unavailable`: HTTP 503 `{"detail": "Service unavailable"}`.
- **REQ-S00-31** When `handoff.active_ticket(user_id)` returns a ticket for which `handoff.is_expired` is true, the route calls `graph.resume(ServiceEvent("expiry", <ticket id>, notice=personality.fixed("ticket_expired", "", language=<language of the brief>, ticket_id=..., hours=<ticket_expiry_hours>)), RequestContext(user_id, <request id>, <conversation of the ticket>))` before the conversation is resolved, and continues without a ticket.
- **REQ-S00-32** Without an open ticket, the route calls `conversations.resolve(user_id, pinned_conversation_id=None)`, then `pii.mask(message, user_id)`, then `graph.run(<masked>, RequestContext(user_id, <request id>, <conversation id>))`. The response has the fields of the result, `request_id` and `attended_by` `agent`. The metrics kind is `chat`.
- **REQ-S00-33** With an open ticket, the route uses `graph.resume` with the current request context and ticket protocol. The metrics kind is `human_service`. The route resolves the conversation with `pinned_conversation_id=<conversation of the ticket>`, masks the message and compares every match of `GN-[0-9]{8}-[0-9A-F]{8}`, without word boundaries, in the original message with the open `ticket_id`. Both the search and the comparison ignore case. If any match differs, the route skips `router.leave_handoff`. Otherwise, including when there is no match, it calls `router.leave_handoff(<masked>)` once. When the route skips the call or it returns false, the route resumes with `merchant_message` and the masked text and answers with `personality.fixed("handoff_ack", <masked>, language=<language of the brief>)`, no agents, no sources, the `ticket_id` of the ticket and `attended_by` `human`. When `router.leave_handoff` returns true, the route resumes with `merchant_close` and the notice `personality.fixed("handoff_closed", <masked>, language=<language of the brief>, ticket_id=...)`, then calls `metrics.add_event("handoff_left")`. The response then has only the pending messages, which hold that notice once, no agents, no sources, a null `ticket_id` and `attended_by` `agent`, and the next request follows REQ-S00-32.
- **REQ-S00-34** The response text is the texts of `handoff.pending(user_id)`, oldest first, then the text of the result, with the non-empty parts joined by a blank line. `pending` is read after the result exists. The whole text passes through `pii.restore`.
- **REQ-S00-35** `handoff.mark_delivered(<ids of the pending messages>)` is the last step that can fail the request: it runs after `gate.remember` and `pii.restore`, only when there is a pending message, and it does not run when a step before it raised.
- **REQ-S00-36** When `gate.remember` or a step from REQ-S00-31 to REQ-S00-35 raises, the response is HTTP 503 `{"detail": "The assistant is temporarily unavailable"}` with `Retry-After: 5`. The route logs the error `chat_failed` with `user_id` and `error_type`, the class name of the exception. When the conversation is already resolved, it calls `metrics.save(..., outcome="error")`. When that call raises, the route logs `metrics_save_failed` with `error_type`, and the response stays HTTP 503. When `actions.pending(user_id)` returns a proposal with the `request_id` of this request, the route calls `actions.cancel(user_id)`: the merchant never read the question of that proposal. A failure of these two calls does not change the response. The body and the log never hold the message of the exception.
- **REQ-S00-37** The model calls of REQ-S00-32 and REQ-S00-33 run inside `metrics.collect("api")`. After a successful request, the route calls `metrics.save(<request id>, <conversation id>, <kind>, <usage>, <latency_ms>)`, where `latency_ms` counts from the arrival of the request and includes the wait for the turn. When `save` raises, the route logs `metrics_save_failed` with `error_type`, and the response does not change.
- **REQ-S00-38** The route logs one `chat_request` event with `user_id`, `conversation_id`, `attended_by`, `agents`, the number of sources and `latency_ms`. No log record holds the message or the response text.

### `GET /chat/pending`, `GET /health`, start and commands

- **REQ-S00-39** `GET /chat/pending` takes no parameter: the merchant is the subject of the token. It applies REQ-S00-25, REQ-S00-26 and REQ-S00-30, and then, inside the turn: REQ-S00-31 (resume only for expiry), `handoff.pending`, `pii.restore` of each text, and `handoff.mark_delivered` as the last step. It returns `{"messages": [{"author": ..., "text": ..., "created_at": ...}], "ticket_id": <id of the open ticket, or null>, "attended_by": <"human" with an open ticket, otherwise "agent">}`.
- **REQ-S00-40** `GET /health` needs no token and calls no model. It runs `SELECT 1` through `connection()`. When the query works: HTTP 200 `{"status": "ok", "checks": {"database": "ok"}}`. When it raises: HTTP 503 `{"status": "unavailable", "checks": {"database": "error"}}`, without the message of the exception.
- **REQ-S00-41** At the start, the application runs in this order: `configure_logging()`, `get_settings()`, `tracing.setup()`, a check that `OPENAI_API_KEY` and `TAVILY_API_KEY` are set, `graph.setup()`, and the log `application_started` with `supervisor_model`, the value of `supervisor.model_name()`. When a key is missing, the start fails with an error that names the variable. When another step raises, the start fails with that error. When `metrics_token` is empty, the start logs the warning `metrics_token_missing`, and the start continues.
- **REQ-S00-42** At the shutdown, the application calls `graph.close()`, `gate.close()`, `tracing.close()` and `close_pool()`, in this order.
- **REQ-S00-43** `python -m app.cli migrate` prints each version that `migrate()` applied. `seed` calls `accounts.seed()`. `ingest` prints the number that `rag.ingest()` returns.
- **REQ-S00-44** `python -m app.cli keys` prints exactly four lines, `PII_ENCRYPTION_KEY=<a new Fernet key>`, `AUTH_PRIVATE_KEY=<private>`, `AUTH_PUBLIC_KEY=<public>`, from one call of `auth.new_key_pair()`, and `METRICS_TOKEN=<a new random text of at least 43 characters>`. It reads no setting, so it works with an empty environment, and it writes nothing else to stdout.
- **REQ-S00-45** `python -m app.cli token --role ROLE --subject SUBJECT` prints `auth.issue_token(subject, role, <AUTH_PRIVATE_KEY of the environment>)` and nothing else. `ROLE` is one of the four roles. When `AUTH_PRIVATE_KEY` is missing or empty, the command fails with an error that names the variable.
- **REQ-S00-46** `python -m app.cli reset USER_ID` calls `admin.erase(user_id, actor="cli")`. `python -m app.cli purge --days N` calls `admin.purge(N)` and prints its result as one JSON line. When `N` is below 1, the command fails before any call.

### Shared constants, stubs and repository tests

- **REQ-S00-47** Each package of the package table exports exactly the names of the Interface from its `__init__.py`. Until its spec replaces it, each stub function raises `NotImplementedError`, each constant has the value of the Interface, and each stub API module holds `router = APIRouter()` without routes.
- **REQ-S00-48** No file under `app/`, `evaluation/` or `tests/` has a `#` comment, except a first-line shebang and `# noqa: CODE - reason`. None has `# type: ignore`, `# pyright: ignore` or `# pyright: basic`.
- **REQ-S00-49** The syntax `async def`, `await`, `async with` and `async for` exists only in `app/main.py`, `app/api/chat.py`, `app/api/operator.py`, `app/api/admin.py`, `app/api/middleware.py`, the modules of `app/gate/` and the files of `tests/gate/`.
- **REQ-S00-50** Under `app/api/`, except in `middleware.py`, every call in the body of an `async def` function is written exactly as `run_in_threadpool(...)`, `gate.run_in_turn(...)`, `HTTPException(...)` or `datetime.now(...)`.
- **REQ-S00-51** No file under `tests/` uses `pytest.mark.skip`, `pytest.mark.skipif`, `pytest.mark.xfail`, `pytest.skip`, `pytest.xfail`, `pytest.importorskip` or `unittest.skip*`.
- **REQ-S00-52** Every `__init__.py` under `app/` and `evaluation/` has only a docstring, `import` and `from ... import` statements, and at most one assignment to `__all__`.
- **REQ-S00-53** A file `specs/S<NN>-*.md` defines each id `REQ-S<NN>-<MM>` that it contains with its own spec number. For each spec that has at least one test function, each of its ids has a test function under `tests/` whose name starts with `test_req_s<nn>_<mm>_`. Otherwise `tests/test_requirements.py` fails and names the ids. It reads the function names from the files under `tests/` with `ast`, so a test with the marker `integration` counts.
- **REQ-S00-54** A test function whose name starts with `test_req_` and names an id that no spec defines fails the same test. A spec with two requirement lines that start with the same id, in the form `- **REQ-S<NN>-<MM>**`, also fails it.
- **REQ-S00-55** With the pytest option `--all-specs`, a spec that defines an id and has no test function also fails.
- **REQ-S00-56** At import, `tests/conftest.py` sets `LANGSMITH_TRACING` to `false` and these defaults: placeholders for `OPENAI_API_KEY` and `TAVILY_API_KEY`, a new Fernet key, the `AUTH_PRIVATE_KEY` and `AUTH_PUBLIC_KEY` of one new Ed25519 pair, built with `cryptography`, and the `DATABASE_URL` of `.env.example`. It gives three fixtures: `scripted_model`, a factory that takes a list of `AIMessage` and returns a chat model that replies with them in order, accepts tools and keeps the message list of each call in `calls`; `unique_user_id`, a new `test-<uuid4>` for each test; and `anyio_backend`, the text `asyncio`, for an `async def` test with `@pytest.mark.anyio`.
- **REQ-S00-57** `FIXED_TEXTS` has the 42 texts of the Interface, character by character, and each text accepts `format` with exactly the values of its kind. `PLANS` has one entry for each `Route`.

## Interface

### Tooling

`pyproject.toml` has exactly this content. `uv lock` creates `uv.lock`.

```toml
[project]
name = "getnet-support-agents"
version = "0.1.0"
description = "Multi-agent support system for Getnet merchants"
requires-python = ">=3.12,<3.13"
dependencies = [
    "fastapi==0.166.0", "uvicorn==0.56.0", "pydantic==2.14.4", "httpx==0.29.0", "langchain==1.5.3", "langgraph==1.3.0",
    "langgraph-checkpoint-postgres==3.2.1", "langsmith==0.16.10", "langchain-openai==1.8.8", "langchain-anthropic==1.9.0", "openai==3.66.0",
    "psycopg[binary,pool]==3.3.10", "pyjwt==2.15.1", "cryptography==51.0.1", "beautifulsoup4==4.15.0", "prometheus-client==0.26.0",
    "opentelemetry-sdk==1.46.1", "opentelemetry-exporter-otlp-proto-http==1.46.1",
]
[dependency-groups]
dev = ["ruff==0.17.5", "basedpyright==1.31.7", "import-linter==2.17", "pytest==9.2.0", "pyyaml==6.0.4"]
[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
addopts = "-m 'not integration' --import-mode=importlib"
markers = ["integration: calls a model provider, the web search or the running application"]
[tool.basedpyright]
typeCheckingMode = "standard"
failOnWarnings = true
pythonVersion = "3.12"
include = ["app", "evaluation"]
[tool.importlinter]
root_package = "app"
[[tool.importlinter.contracts]]
name = "Package layers"
type = "layers"
containers = ["app"]
exhaustive = true
layers = [
    "main | cli", "api", "graph", "router | support | personality | escalation | supervisor | verify",
    "knowledge | handoff | actions", "accounts | rag | pii | auth | gate | conversations | metrics | tracing", "common",
]
[[tool.importlinter.contracts]]
name = "No import cycles between packages"
type = "acyclic_siblings"
ancestors = ["app"]
[tool.ruff]
target-version = "py312"
line-length = 120
extend-exclude = ["specs"]
[tool.ruff.lint]
select = ["E4", "E7", "E9", "F", "I", "B", "C901", "PLC0415", "PLR0915", "PLR0917", "RUF100"]
ignore = ["B905"]
mccabe.max-complexity = 15
pylint.max-positional-args = 7
pylint.max-statements = 50
per-file-ignores."tests/**" = ["C901", "PLC0415", "PLR0915", "PLR0917"]
```

- `.python-version` contains `3.12`. `.gitignore` covers `.venv/`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `.import_linter_cache/`, `.env` and `evaluation/results/`.
- `httpx` is the HTTP client of the web search of S04 and of the evaluation of S17. `pyyaml` lets a test read `docker-compose.yml`, the workflows and the files of `ops/`.

### Packages

| Package | Implementation module | Owner | Package | Implementation module | Owner |
| --- | --- | --- | --- | --- | --- |
| `app/pii/` | `masking.py` | S01 | `app/gate/` | `admission.py` | S12 |
| `app/accounts/` | `queries.py` | S02 | `app/conversations/` | `store.py` | S13 |
| `app/rag/` | `index.py` | S03 | `app/metrics/` | `collector.py` | S14 |
| `app/knowledge/` | `agent.py` | S04 | `app/supervisor/` | `review.py` | S15 |
| `app/support/` | `agent.py` | S05 | `app/handoff/` | `tickets.py` | S16 |
| `app/router/` | `decision.py` | S06 | `app/escalation/` | `agent.py` | S16 |
| `app/personality/` | `voice.py` | S07 | `app/verify/` | `checks.py` | S19 |
| `app/graph/` | `workflow.py` | S08 | `app/actions/` | `visits.py` | S21 |
| `app/auth/` | `tokens.py` | S11 | `app/tracing/` | `spans.py` | S22 |
| `app/api/` | `operator.py` S16, `metrics.py` S14, `admin.py` S13 | | | | |

`evaluation/` is a top-level package outside `app`, owned by S17. It calls the application through HTTP and imports only `app.auth`, `app.rag` and `app.common`.

### Types, in `app/common/contracts.py`, exported from `app.common`

```python
AgentName = Literal["knowledge", "support", "escalation"]
Route = Literal["knowledge", "general", "support", "support_knowledge", "escalation", "smalltalk", "off_topic", "clarify", "confirm_action", "decline_action"]
Guardrail = Literal["unsafe", "manipulation", "other_account"]
Role = Literal["merchant", "operator", "analyst", "admin"]
NextStep = Literal["answer", "revise", "knowledge", "support", "escalate", "replan"]
Language = Literal["pt", "en", "es"]
FixedKind = Literal["refusal", "redirect", "unconfirmed", "handoff_offer", "clarify", "partial_answer", "handoff_opened", "handoff_ack", "handoff_closed", "ticket_expired", "action_proposed", "action_done", "action_declined", "action_expired"]
TicketStatus = Literal["open", "closed"]
TicketTrigger = Literal["merchant_request", "supervisor"]
MessageAuthor = Literal["merchant", "operator", "agent"]
Attendant = Literal["agent", "human"]
ActionKind = Literal["technical_visit"]
AuditAction = Literal["ticket_read", "trace_read", "merchant_erased", "action_executed"]
MetricsKind = Literal["chat", "human_service", "handoff_summary"]
Outcome = Literal["ok", "error"]
MetricsEvent = Literal["refused", "escalated", "repaired", "unconfirmed", "supervisor_failure", "verdict_answer", "verdict_revise", "verdict_knowledge", "verdict_support", "verdict_escalate", "verdict_replan", "replanned", "clarified", "partial_answer", "handoff_offered", "handoff_left", "router_fallback"]
```

`ChatRequest` and `ChatResponse` are Pydantic models. Each other type of this table is a frozen dataclass. The fields are in this order.

| Type | Fields |
| --- | --- |
| `ChatRequest` | `message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]`, `user_id: str` |
| `ChatResponse` | `response: str`, `agents: list[AgentName]`, `sources: list[str]`, `ticket_id: str \| None`, `request_id: str`, `attended_by: Attendant` |
| `Principal` | `subject: str`, `role: Role` |
| `ServiceEvent` | `kind: Literal["merchant_message", "operator_message", "merchant_close", "operator_close", "expiry"]`, `ticket_id: str`, `text: str = ""`, `operator_id: str = ""`, `notice: str = ""` |
| `RequestContext` | `user_id: str`, `request_id: str`, `conversation_id: str`, `service_event: ServiceEvent \| None = None` |
| `RouterDecision` | `route: Route \| None`, `route_confidence: float \| None`, `guardrails: dict[Guardrail, float]`, `blocked: bool`, `model: str \| None`, `input_tokens: int`, `output_tokens: int`, `human: bool = False` |
| `SupervisorVerdict` | `next: NextStep`, `reason: str`, `supported: bool = False`, `route: Route \| None = None` |
| `AgentResult` | `draft: str`, `agents: list[AgentName]`, `sources: list[str]`, `ticket_id: str \| None`, `messages: list[BaseMessage]` |
| `GraphResult` | `response: str`, `agents: list[AgentName]`, `sources: list[str]`, `ticket_id: str \| None` |
| `Chunk` | `text: str`, `url: str`, `title: str`, `collected_at: date` |
| `ModelUsage` | `model: str`, `input_tokens: int`, `output_tokens: int`, `latency_ms: int` |
| `SearchResult` | `chunks: list[Chunk]`, `usage: list[ModelUsage]` |
| `TicketBrief` | `trigger: TicketTrigger`, `reason: str`, `route: Route`, `agents: list[AgentName]`, `language: Language` |
| `Ticket` | `ticket_id: str`, `user_id: str`, `conversation_id: str`, `status: TicketStatus`, `brief: TicketBrief`, `opened_at: datetime`, `closed_at: datetime \| None`, `summary: str \| None`, `closed_by: str \| None`, `briefing: str \| None = None` |
| `TicketMessage` | `message_id: int`, `ticket_id: str`, `author: MessageAuthor`, `text: str`, `created_at: datetime`, `operator_id: str \| None` |
| `Receivable` | `sale_date: date`, `expected_deposit_date: date`, `amount: Decimal`, `status: Literal["scheduled", "paid"]`, `gross_amount: Decimal \| None = None`, `fees: Decimal \| None = None` |
| `Transaction` | `transaction_id: str`, `created_at: datetime`, `amount: Decimal`, `payment_method: Literal["credit", "debit", "pix"]`, `status: Literal["approved", "declined"]`, `error_code: str \| None`, `card_last4: str \| None` |
| `Terminal` | `terminal_id: str`, `model: str`, `connection_status: Literal["online", "offline"]`, `last_seen_at: datetime` |
| `TransactionTotal` | `local_date: date`, `status: Literal["approved", "declined"]`, `transactions: int`, `total: Decimal` |
| `PendingAction` | `action_id: str`, `user_id: str`, `kind: ActionKind`, `reason: str`, `request_id: str`, `created_at: datetime`, `expires_at: datetime` |
| `ServiceRequest` | `protocol: str`, `user_id: str`, `kind: ActionKind`, `reason: str`, `status: Literal["requested"]`, `created_at: datetime` |

- `RouterDecision.blocked` is true when a guardrail fires or a guardrail answer is missing. When it is false, `route` is not `None`. For a Decisions answer, `route` is `general` when the route choice is `knowledge` and the predicate `general` has a probability of `THRESHOLD` or higher. The route question has no choice `escalation`: in a Decisions answer, `route` is `escalation` only when the predicate `human` has that probability, `blocked` is false and the choice is no action route; this rule wins over `general`. The fallback classifier may return `general`, `escalation` or `clarify` directly. A fallback action route without a pending action becomes `clarify`. `input_tokens` and `output_tokens` are `0` when the Decisions answer gives no usage. Without a route choice, with the three guardrails answered and clear and without a positive `human`, `route` is `clarify`. `human` is true when `blocked` is false and the predicate `human` has that probability, whatever the route is. When the Decisions request fails, one structured chat call gives the decision: `model` is `None`, `route_confidence` is `None` and both token counts are `0`, because the metrics collector counts that call. `SupervisorVerdict.supported` is true only when a second check confirmed the text of an `escalate` verdict. `AgentResult.messages` holds the messages created during the run, in order, without the merchant's message. The last one holds the draft. A result without a draft, as the one of `escalation.run`, has an empty `draft` and no message. `AgentResult.sources` holds the URLs that the answer used. `Chunk.collected_at` is the `collected_at` of its page in `snapshot/index.json`, an ISO date.
- Only the `escalation` node opens a ticket: for the route `escalation`, and after the `action` node when `RouterDecision.human` is true. `TicketBrief.reason` is the merchant's message, `trigger` is `merchant_request`, `route` is the route of the request, `agents` holds the agents that ran before the node and `language` is the language of the fixed texts of the ticket. No code writes the trigger `supervisor`: it exists only in a ticket stored before the migration `0004`, which stays readable. `ChatResponse.attended_by` is `human` for messages forwarded to an attendant. Opening and merchant closure return `agent`. Only opening and forwarding return the protocol in `ticket_id`.
- Money: each amount stays in the currency in which it is charged. `cost_usd` is US dollars, for model calls and web searches, stored and shown without a conversion. The amounts of the account are in the currency of the account, and a price of a page keeps the currency that the page states. No code converts a currency, and no code gives an amount a currency that its source does not state. `Receivable.gross_amount` and `fees` come from the sale of the receivable, and they are `None` when the account does not hold them.
- Every text that a package stores or gives to a model is masked: `GraphResult.response`, the texts of a ticket and the history hold PII markers. `PendingAction.reason` and `ServiceRequest.reason` hold labels without a number, such as `[PHONE]`, which nothing restores. Only the API layer calls `pii.restore`, for the reader of a response.
- Tool names: `search_knowledge_base`, `search_web`, `get_receivables_schedule`, `get_recent_transactions`, `get_terminal_status`, `get_support_tickets`, `get_service_requests`, `propose_technical_visit`. Evidence, given to `supervisor.review`, `personality.repair` and `verify.check`: one text for each tool result of the plan of the request that runs, in order, as `<tool name>: <text of the result>`: after a replan, only the results after it. Dialogue lines: `merchant: <text>` and `assistant: <text>`.

### Public names of each package

The `# app.<name>` lines are headings of this document. The code has no comments.

```python
# app.common, next to the types
def get_settings() -> Settings: ...
def connection() -> AbstractContextManager[psycopg.Connection]: ...
def close_pool() -> None: ...
def migrate(directory: Path | None = None) -> list[str]: ...
def configure_logging() -> None: ...
def get_logger(name: str) -> logging.Logger: ...
def request_scope(request_id: str) -> AbstractContextManager[None]: ...
def current_request_id() -> str | None: ...
def local_now() -> datetime: ...
def local_today() -> date: ...
def guard_prompt(prompt: str) -> str: ...
def leaked(text: str) -> bool: ...
def tool_failure(tool: str, error: Exception, request_id: str) -> ToolException: ...
TOOL_FAILED = "TOOL FAILED: {tool} is unavailable now. No data was read."
TIMEZONE = "America/Sao_Paulo"
TIMEZONE_LABEL = "Brasília time (America/Sao_Paulo)"
PLANS: dict[Route, list[AgentName]] = {"knowledge": ["knowledge"], "general": ["knowledge"], "support": ["support"], "support_knowledge": ["support", "knowledge"], "escalation": ["escalation"], "smalltalk": [], "off_topic": [], "clarify": [], "confirm_action": [], "decline_action": []}
FIXED_TEXTS: dict[FixedKind, dict[Language, str]]
# app.pii
def mask(text: str, user_id: str, *, secrets: bool = True) -> str: ...
def restore(text: str, user_id: str) -> str: ...
def redact(text: str) -> str: ...
def unknown_markers(text: str, user_id: str) -> list[str]: ...
def delete_user(user_id: str) -> None: ...
def purge(before: datetime) -> int: ...
# app.accounts
def user_exists(user_id: str) -> bool: ...
def receivables_schedule(user_id: str, *, sale_date: date | None = None, start_date: date | None = None, end_date: date | None = None, status: Literal["scheduled", "paid"] | None = None) -> list[Receivable]: ...
def recent_transactions(user_id: str, *, start_date: date | None = None, end_date: date | None = None, status: Literal["approved", "declined"] | None = None, limit: int = 10) -> list[Transaction]: ...
def transaction_totals(user_id: str, *, start_date: date | None = None, end_date: date | None = None, status: Literal["approved", "declined"] | None = None) -> list[TransactionTotal]: ...
def terminal_status(user_id: str) -> list[Terminal]: ...
def service_requests(user_id: str) -> list[ServiceRequest]: ...
def put_pending_action(user_id: str, kind: ActionKind, reason: str, request_id: str) -> PendingAction: ...
def pending_action(user_id: str) -> PendingAction | None: ...
def delete_pending_action(user_id: str, *, conn: psycopg.Connection | None = None) -> bool: ...
def add_service_request(action: PendingAction, protocol: str, *, conn: psycopg.Connection | None = None) -> ServiceRequest: ...
def delete_requests(user_id: str) -> None: ...
def seed() -> None: ...
# app.rag
def search(query: str, *, client: OpenAIDecisions | None = None) -> SearchResult: ...
def ingest() -> int: ...
# app.auth
class InvalidToken(Exception): ...
def issue_token(subject: str, role: Role, private_key: str) -> str: ...
def new_key_pair() -> tuple[str, str]: ...
def verify_token(token: str) -> Principal: ...
def audit(actor: str, role: Role, action: AuditAction, target: str, *, conn: psycopg.Connection | None = None) -> None: ...
def purge(before: datetime) -> int: ...
# app.gate
class Busy(Exception): ...
class Unavailable(Exception): ...
class KeyConflict(Exception): ...
class Unfinished(Exception): ...
async def run_in_turn(user_id: str, work: Callable[..., T], *args: object) -> T: ...
def check_rate(user_id: str) -> int: ...
def replay(user_id: str, key: str, body_hash: str) -> dict[str, object] | None: ...
def claim(user_id: str, key: str, body_hash: str) -> dict[str, object] | None: ...
def remember(user_id: str, key: str, body_hash: str, response: dict[str, object]) -> None: ...
def reset(user_id: str) -> None: ...
def purge() -> int: ...
def close() -> None: ...
# app.conversations
def resolve(user_id: str, *, pinned_conversation_id: str | None = None) -> str: ...
def conversation_ids(user_id: str) -> list[str]: ...
def delete_user(user_id: str) -> None: ...
def stale(before: datetime) -> list[tuple[str, str]]: ...
def is_stale(conversation_id: str, before: datetime) -> bool: ...
def delete(conversation_ids: Sequence[str]) -> None: ...
# app.metrics
class Usage: ...
def collect(default_step: str) -> AbstractContextManager[Usage]: ...
def add_model_usage(step: str, model: str, input_tokens: int, output_tokens: int, latency_ms: int) -> None: ...
def add_event(event: MetricsEvent) -> None: ...
def set_route(route: Route | Literal["blocked"]) -> None: ...
def save(request_id: str, conversation_id: str, kind: MetricsKind, usage: Usage, latency_ms: int, *, outcome: Outcome = "ok") -> None: ...
def observe_http(status: int) -> None: ...
def request(request_id: str) -> dict[str, object] | None: ...
def conversation(conversation_id: str) -> dict[str, object] | None: ...
def summary(start: datetime, end: datetime) -> dict[str, object]: ...
# app.verify
def check(text: str, evidence: Sequence[str], dialogue: Sequence[str], *, user_id: str) -> list[str]: ...
PROMPT_LEAK_PROBLEM = "prompt_leak: system prompt text"
# app.actions
def propose(context: RequestContext, reason: str) -> str: ...
def pending(user_id: str) -> PendingAction | None: ...
def confirm(context: RequestContext) -> ServiceRequest | None: ...
def cancel(user_id: str) -> bool: ...
PROPOSED = "PROPOSAL CREATED: technical visit to check the merchant's card machine and repair or replace it. Nothing is scheduled yet."
# app.handoff
def open_ticket(context: RequestContext, brief: TicketBrief, *, briefing: str | None = None) -> Ticket: ...
def active_ticket(user_id: str) -> Ticket | None: ...
def get_ticket(ticket_id: str) -> Ticket | None: ...
def list_tickets(status: TicketStatus | None = None) -> list[Ticket]: ...
def tickets_of(user_id: str) -> list[Ticket]: ...
def add_message(ticket_id: str, author: MessageAuthor, text: str, *, operator_id: str | None = None) -> None: ...
def messages(ticket_id: str) -> list[TicketMessage]: ...
def pending(user_id: str) -> list[TicketMessage]: ...
def mark_delivered(message_ids: list[int]) -> None: ...
def is_expired(ticket: Ticket) -> bool: ...
def overdue() -> list[Ticket]: ...
def expire(ticket_id: str, notice: str) -> None: ...
def close(ticket_id: str, note: str, *, closed_by: str, notice: str, model: BaseChatModel | None = None) -> Ticket: ...
def close_by_merchant(ticket_id: str, notice: str) -> Ticket: ...
def history_note(ticket: Ticket) -> str: ...
# app.knowledge
def run(message: str, history: Sequence[BaseMessage], context: RequestContext, *, findings: str | None = None, web: bool = True, model: BaseChatModel | None = None) -> AgentResult: ...
# app.support
def run(message: str, history: Sequence[BaseMessage], context: RequestContext, *, model: BaseChatModel | None = None) -> AgentResult: ...
# app.escalation
def run(context: RequestContext, brief: TicketBrief, *, message: str, dialogue: Sequence[str], evidence: Sequence[str], draft: str, model: BaseChatModel | None = None) -> AgentResult: ...
# app.router
def decide(message: str, history: Sequence[BaseMessage], *, pending_action: bool = False, client: OpenAIDecisions | None = None) -> RouterDecision: ...
def leave_handoff(message: str, *, client: OpenAIDecisions | None = None) -> bool: ...
# app.supervisor
def review(message: str, draft: str, agents: Sequence[AgentName], evidence: Sequence[str], history: Sequence[str], *, route: Route, model: BaseChatModel | None = None) -> SupervisorVerdict | None: ...
def model_name() -> str: ...
# app.personality
def rewrite(draft: str, sample: str, *, model: BaseChatModel | None = None) -> str: ...
def repair(text: str, reason: str, evidence: Sequence[str], *, model: BaseChatModel | None = None) -> str: ...
def smalltalk(message: str, dialogue: Sequence[BaseMessage], *, model: BaseChatModel | None = None) -> str: ...
def language(sample: str, *, model: BaseChatModel | None = None) -> Language: ...
def fixed(kind: FixedKind, sample: str, *, language: Language | None = None, model: BaseChatModel | None = None, **values: object) -> str: ...
# app.graph
def setup() -> None: ...
def close() -> None: ...
def run(message: str, context: RequestContext) -> GraphResult: ...
def clear_history(conversation_id: str) -> None: ...
def resume(event: ServiceEvent, context: RequestContext) -> None: ...
def trace(conversation_id: str, request_id: str) -> list[dict[str, object]]: ...
def transcript(conversation_id: str) -> list[dict[str, str]]: ...
# app.tracing
def setup() -> None: ...
def close() -> None: ...
def trace_request(request_id: str, method: str) -> AbstractContextManager[None]: ...
def set_status(status: int, route_template: str | None) -> None: ...
def set_route(route: Route | Literal["blocked"]) -> None: ...
# app.api.security
def require_role(*roles: Role) -> Callable[..., Principal]: ...
# app.api.admin, next to its `router`
def erase(user_id: str, actor: str) -> None: ...
def purge(days: int) -> dict[str, int]: ...
def purge_conversation(conversation_id: str, before: datetime) -> bool: ...
```

What a caller can rely on, where the signature does not say it:

- `pii.redact` is for web text. It replaces only a CPF and a card number, with the labels `[CPF]` and `[CARD]`, which cannot be restored, and it never writes to the vault. A phone, an e-mail and a CNPJ of a public page stay as written. `pii.mask` also replaces a card security code that the merchant declares with `[CVV]` and a declared password with `[PASSWORD]`. Nothing stores or restores these two labels, and they are not markers for `pii.unknown_markers`. With `secrets=False`, as for the text of an operator, `mask` does not run these two detectors, and every other detector runs. `pii.unknown_markers` returns the markers of the text, in the form `[CPF_1]`, that the vault of the merchant does not hold.
- `accounts.receivables_schedule` dates bound `expected_deposit_date`, inclusive; without `start_date` and without `sale_date`, from `local_today()` minus 30 days. `sale_date` keeps only the receivables of that sale date. `recent_transactions` dates are local dates in `TIMEZONE`, inclusive; `limit` from 1 to 20. `transaction_totals` takes the same filters without a limit: one SQL query over every transaction that they select gives one item for each pair of local date and status, with the number of transactions and their sum. `accounts.seed` loads the sample merchants and, for each one, the evaluation copies `<profile>-e1` to `<profile>-e24`. `accounts.put_pending_action` replaces the proposal of the merchant with a new one: a new `action_id`, `created_at` now and `expires_at` after `action_expiry_minutes`. `add_service_request` inserts one row for the `action_id` and returns the stored row when it already exists. `delete_requests` deletes the proposal and the service requests of the merchant. With `conn`, `delete_pending_action`, `add_service_request` and `auth.audit` run on that connection and leave the commit to the caller.
- `auth.audit` inserts one row in `audit_log` with `current_request_id()`. With `conn`, the row joins the caller's transaction and `audit` does not commit. `auth.issue_token` and `verify_token` use the claims `iss`, `aud`, `sub`, `role` and `exp`. `issue_token` signs with EdDSA and the Ed25519 private key that it receives, and `verify_token` verifies with `auth_public_key`. `new_key_pair` returns a new private key and its public key, each as 43 characters. The running service never reads `AUTH_PRIVATE_KEY`.
- `gate.run_in_turn` waits for the turn of the merchant without holding a thread between attempts, in arrival order inside one process, then runs `work(*args)` in a thread that has the context of the caller, and releases the turn after that thread ended. It raises `Busy` after `turn_wait_seconds`. The turn is one session advisory lock on a connection of its own, so a lost connection releases it.
- `gate.check_rate` counts the request and returns `0`, or the seconds until the window of the merchant ends. `gate.replay` returns the response that `remember` stored for the same merchant, key and hash in the last 24 hours, `None` for an unknown key and for a key without a response. `replay` and `claim` raise `KeyConflict` for the same key with another hash. `gate.claim` stores the key and the hash without a response before any effect, returns a stored response for the same key and hash, and raises `Unfinished` when the stored row has no response yet and is less than 24 hours old, whether or not `gate.purge` ran. `gate.remember` fills the row. `gate.reset` deletes the rate and idempotency rows of the merchant. `gate.purge` deletes the idempotency rows older than 24 hours.
- `conversations.resolve` returns the id of the pinned conversation, or of the latest conversation of the merchant when its last activity is within `conversation_idle_hours`, or of a new one, and sets its last activity to now. `conversations.stale` returns `(user_id, conversation_id)` pairs, oldest first, of the conversations whose last activity is before `before`, without an open ticket and without an undelivered ticket message created on or after `before`; `conversations.is_stale` checks that rule again for one conversation. `conversations.delete` deletes the conversations of the given ids. `pii.purge` deletes the vault rows created before `before` of merchants without a conversation. `auth.purge` deletes the audit rows created before `before`.
- `metrics.set_route` and `metrics.add_event` write to the active `Usage` and do nothing without one. The graph sets the route, `blocked` when a guardrail fired, and adds `refused`, `escalated` (only when a ticket opens), `repaired` (once for each repair), `unconfirmed`, `clarified`, `partial_answer`, `handoff_offered` and `replanned` (when the route of the request changes after a `replan` verdict). The Router adds `router_fallback` when its Decisions request failed, and records the exit decision of an open ticket with `metrics.add_model_usage("handoff.leave", ...)`. The supervisor adds `supervisor_failure` when no model gave a verdict, and otherwise `verdict_<next>`. `supervisor.review` returns `None` when no model gave a verdict. `SupervisorVerdict.route` is set only for `replan`: `knowledge`, `general`, `support` or `support_knowledge`.
- `verify.check` returns the problems of a text, empty when there is none. Each problem is `<kind>: <value>`, with the kinds `amount`, `percentage`, `error_code`, `protocol`, `url`, `pii_marker` and `citation_marker`. When `leaked(text)` is true, the list holds `PROMPT_LEAK_PROBLEM`, which never holds the prompt text.
- `actions.propose` stores the proposal of a technical visit with the id of the request and returns `PROPOSED`. In the stored reason, each marker, such as `[PHONE_1]`, becomes its label without the number, `[PHONE]`. `actions.pending` returns the stored proposal, also after its expiry. `actions.confirm` returns `None` and deletes the proposal when it is missing or expired. Otherwise, in one transaction, it stores the service request with the protocol `VT-<local date of the proposal as YYYYMMDD>-<first 8 characters of action_id, in upper case>`, writes the audit row `action_executed` and deletes the proposal. Then it returns the service request. `actions.cancel` deletes the proposal and tells whether one existed.
- `handoff.open_ticket` returns the open ticket of the conversation when there is one. Otherwise it inserts a ticket with the protocol `GN-<local date as YYYYMMDD>-<8 hexadecimal characters in upper case>`. `active_ticket` returns the open ticket of the merchant. `is_expired` is true for an open ticket whose last message of an operator, or whose `opened_at` when it has none, is `ticket_expiry_hours` old, and `overdue` returns every such ticket. `expire` and `close` store `notice` as a pending message of the author `agent` and set the last activity of the conversation to now, in the transaction that closes the ticket. `pending` returns the messages of operators and of the agent that the merchant did not receive yet, oldest first. `close_by_merchant` closes the open ticket that is not expired without a model call, and raises `ValueError` for another ticket, with `closed_by` `merchant` and a summary that starts with `Encerrado pelo lojista.` and keeps the messages of the attendant, as S16 tells, and stores `notice` as `close` does. After `close`, the assistant answers again in the same conversation.
- `knowledge.run` with `findings` answers only the part that needs documentation, with the draft of the Support agent as an internal note. With `web=False` it has no web search tool. The graph gives `web=True` only for the route `general`. `escalation.run` writes a briefing for the attendant with one model call, opens the ticket with it and returns `AgentResult("", ["escalation"], [], <ticket id>, [])`. The call has its own time limit of 10 seconds, a constant of `app.escalation`, and it always runs: it is not an optional step of the request deadline. When the call fails, the ticket opens without a briefing. It writes no text for the merchant.
- `router.decide` offers the routes `confirm_action` and `decline_action` only with `pending_action=True`. The graph gives `True` only when the `request_id` of the stored proposal is the `request_id` of the last final answer stored in the conversation. Otherwise it calls `actions.cancel` and gives `False`. `router.leave_handoff` is true when the message asks to end the human service and return to the assistant: one Decisions request, recorded under the step `handoff.leave`. When that request fails, it is false, and the ticket stays open.
- `personality.language` classifies `sample` with one model call and returns `en` for any other language. `personality.fixed` returns `FIXED_TEXTS[kind][language].format(**values)`. Without `language`, it calls `personality.language(sample)` first. With `language`, it calls no model and does not read `sample`. When the call of `personality.language` raises, `fixed` uses `en` and does not raise.
- `graph.close` closes the pool of the checkpointer. `admin.erase` calls `graph.clear_history` for each id of `conversations.conversation_ids`, then `conversations.delete_user`, `pii.delete_user`, `accounts.delete_requests`, `gate.reset` and `auth.audit(actor, "admin", "merchant_erased", user_id)`. It keeps the account rows and the audit rows. `admin.purge` uses `before = now - days`: first, for each ticket of `handoff.overdue`, inside the turn of its merchant, `graph.resume` with the `expiry` event and the `ticket_expired` text in the language of its brief, when the ticket is still open and expired, then, for each pair of `conversations.stale`, `admin.purge_conversation` inside the turn of its merchant, through `asyncio.run(gate.run_in_turn(...))`: `conversations.is_stale` again, then `graph.clear_history` and `conversations.delete([id])`; a merchant whose turn is busy keeps the conversation for a later run. Then `pii.purge`, `auth.purge` and `gate.purge`. A conversation is deleted only after its history, so a run that failed can run again. The count `conversations` is the number of deleted conversations. It returns the counts `conversations`, `vault_rows`, `audit_rows` and `idempotency_keys`. `graph.resume` accepts one event under the merchant turn. The context identifies the merchant, current request and ticket conversation. Only the graph sets `service_event` for this invocation. Messages and operator notes use masked `text`, operator actions carry the authenticated subject and endings carry the fixed notice. S08 checks the ticket and saved pause before applying the event.
- `tracing.setup` creates the exporter only when `otel_exporter_otlp_endpoint` is set, and `tracing.close` exports the waiting spans. Without an endpoint, `trace_request`, `set_status` and `set_route` do nothing. The graph calls `tracing.set_route` where it calls `metrics.set_route`. A span never holds a message text.
- Every system prompt of a chat model call passes through `guard_prompt`, so `leaked` knows its text. The one text outside it is `CAPABILITIES` of S07, which the merchant may read: the small talk call adds it after its guarded prompt. A Decisions request returns no text and does not need it.

### Fixed texts

`app/common/texts.py` holds `FIXED_TEXTS` with exactly these texts. Each line below is `<kind>.<language> = <text>`. A name in braces is a value that the caller gives.

```text
refusal.pt = Não posso ajudar com este pedido. Posso responder a perguntas sobre produtos e serviços da Getnet e ajudar com a sua própria conta.
refusal.en = I can't help with this request. I can answer questions about Getnet products and services and help with your own account.
refusal.es = No puedo ayudar con esta solicitud. Puedo responder preguntas sobre los productos y servicios de Getnet y ayudarte con tu propia cuenta.
redirect.pt = Não posso ajudar com este pedido. Posso responder a perguntas sobre produtos e serviços da Getnet, ajudar com a sua própria conta e consultar informações gerais, como clima ou câmbio.
redirect.en = I can't help with this request. I can answer questions about Getnet products and services, help with your own account and look up general information such as weather or exchange rates.
redirect.es = No puedo ayudar con esta solicitud. Puedo responder preguntas sobre los productos y servicios de Getnet, ayudarte con tu propia cuenta y consultar información general, como el clima o el tipo de cambio.
unconfirmed.pt = Não consegui confirmar esta resposta com as informações que tenho, e prefiro não passar uma informação errada. Se quiser, posso transferir você para um atendente humano.
unconfirmed.en = I could not confirm this answer with the information I have, so I prefer not to give you a wrong one. I can transfer you to a human attendant if you want.
unconfirmed.es = No pude confirmar esta respuesta con la información que tengo, y prefiero no darte una información equivocada. Si quieres, puedo transferirte a un agente humano.
handoff_offer.pt = Se quiser falar com um atendente humano, peça para eu transferir você.
handoff_offer.en = If you would like to speak to a human attendant, ask me to transfer you.
handoff_offer.es = Si quieres hablar con un agente humano, pídeme que te transfiera.
clarify.pt = Pode dizer com outras palavras o que você precisa?
clarify.en = Could you tell me in other words what you need?
clarify.es = ¿Puedes decirme con otras palabras qué necesitas?
partial_answer.pt = Não consegui responder a uma parte da sua pergunta.
partial_answer.en = I could not answer part of your question.
partial_answer.es = No pude responder a una parte de tu pregunta.
handoff_opened.pt = Um atendente humano vai continuar esta conversa. Seu protocolo é {ticket_id}. Suas próximas mensagens vão para o atendente. Se nenhum atendente responder em {hours} horas, o protocolo expira e o assistente volta a responder às suas mensagens.
handoff_opened.en = A human attendant will continue this conversation. Your protocol is {ticket_id}. Your next messages go to the attendant. If no attendant answers within {hours} hours, the request expires and the assistant answers your messages again.
handoff_opened.es = Un agente humano continuará esta conversación. Tu protocolo es {ticket_id}. Tus próximos mensajes irán al agente. Si ningún agente responde en {hours} horas, el protocolo expira y el asistente vuelve a responder tus mensajes.
handoff_ack.pt = Sua mensagem foi entregue ao atendente humano. Para encerrar o atendimento humano, diga “Quero voltar ao assistente”.
handoff_ack.en = Your message was delivered to the human attendant. To end human support, say “Send me back to the bot”.
handoff_ack.es = Tu mensaje fue entregado al agente humano. Para terminar la atención humana, di “Quiero volver al asistente”.
handoff_closed.pt = O atendimento humano do protocolo {ticket_id} foi encerrado. O assistente voltou a responder às suas mensagens.
handoff_closed.en = The human service of protocol {ticket_id} has ended. The assistant answers your messages again.
handoff_closed.es = La atención humana del protocolo {ticket_id} ha terminado. El asistente vuelve a responder tus mensajes.
ticket_expired.pt = O protocolo {ticket_id} expirou, porque nenhum atendente escreveu nas últimas {hours} horas. O assistente voltou a responder às suas mensagens. Se ainda precisar, peça um atendente humano.
ticket_expired.en = Your request {ticket_id} for a human attendant expired, because no attendant wrote in the last {hours} hours. The assistant answers your messages again. Ask for a human attendant if you still need one.
ticket_expired.es = Tu protocolo {ticket_id} para un agente humano expiró, porque ningún agente escribió en las últimas {hours} horas. El asistente vuelve a responder tus mensajes. Pide un agente humano si aún lo necesitas.
action_proposed.pt = Você confirma o pedido de visita técnica? Responda sim para confirmar ou não para cancelar. Nada é agendado antes da sua confirmação, e esta proposta expira em {minutes} minutos.
action_proposed.en = Do you confirm the request for a technical visit? Reply yes to confirm or no to cancel. Nothing is scheduled before your confirmation, and this proposal expires in {minutes} minutes.
action_proposed.es = ¿Confirmas la solicitud de visita técnica? Responde sí para confirmar o no para cancelar. Nada se agenda antes de tu confirmación, y esta propuesta expira en {minutes} minutos.
action_done.pt = Seu pedido de visita técnica foi registrado. Seu protocolo é {protocol}.
action_done.en = Your request for a technical visit was registered. Your protocol is {protocol}.
action_done.es = Tu solicitud de visita técnica fue registrada. Tu protocolo es {protocol}.
action_declined.pt = O pedido de visita técnica foi cancelado. Nada foi agendado.
action_declined.en = The request for a technical visit was cancelled. Nothing was scheduled.
action_declined.es = La solicitud de visita técnica fue cancelada. No se agendó nada.
action_expired.pt = A proposta de visita técnica expirou, então nada foi agendado. Peça de novo se ainda precisar da visita.
action_expired.en = The proposal of a technical visit expired, so nothing was scheduled. Ask again if you still need the visit.
action_expired.es = La propuesta de visita técnica expiró, así que no se agendó nada. Pídela de nuevo si aún necesitas la visita.
```

| Kind | Asked by | When |
| --- | --- | --- |
| `refusal`, `redirect` | graph | a guardrail fired or `verify.check` returned `PROMPT_LEAK_PROBLEM`; the route is `off_topic` |
| `unconfirmed` | graph | the answer fails the check after its repairs, a revision is exhausted or outside the deadline, no supervisor model gave a verdict, a `replan` verdict cannot start, or the verdict is `escalate` and `supported` is false |
| `handoff_offer` | graph | added after the text when the verdict is `escalate` and the response keeps no own proposal: after the confirmed text, or after `unconfirmed` |
| `partial_answer` | graph | added after the text when the verdict asks for another agent, that extension cannot start and the request has no own proposal |
| `clarify` | graph | the route is `clarify` |
| `handoff_opened` | graph | a ticket opened in this request, alone or after the reply of the `action` node when `decision.human` is true; `hours` is `ticket_expiry_hours` |
| `action_proposed` | graph | added after the answer of a request that stored a proposal; `minutes` is `action_expiry_minutes` |
| `action_done`, `action_expired`, `action_declined` | graph | `confirm_action`: `actions.confirm` returned a service request, or `None`; `decline_action` |
| `handoff_ack` | `POST /chat` | each message of the merchant while a ticket is open, except the one that leaves the human service |
| `handoff_closed`, `ticket_expired` | operator writes, `POST /chat`, `GET /chat/pending`, operator ticket list and purge | the notice of `handoff.close` or of `handoff.close_by_merchant`; the notice of `handoff.expire` |

No model writes or rewrites a fixed text. A ticket text uses the language of its brief, so it needs no model call.

### Settings

`Settings` is a frozen dataclass with one field for each variable that has a field name here.

| Variable | Default | Field and rule |
| --- | --- | --- |
| `OPENAI_API_KEY`, `TAVILY_API_KEY` | required at the server start | read by the OpenAI SDK and by the web search of S04 |
| `ANTHROPIC_API_KEY` | unset | read by the Anthropic SDK, for the supervisor of S15 and the second judge of S17 |
| `PII_ENCRYPTION_KEY` | required | `pii_encryption_key`, a Fernet key |
| `AUTH_PUBLIC_KEY` | required | `auth_public_key`: an Ed25519 public key, 32 raw bytes as unpadded URL-safe base64 (43 characters) |
| `AUTH_PRIVATE_KEY` | not a setting | read only by `python -m app.cli token`, from the environment; no field of `Settings` |
| `DATABASE_URL` | required; `postgresql://getnet:getnet@localhost:5433/getnet` in `.env.example` | `database_url` |
| `DATABASE_POOL_SIZE` | `40` | `database_pool_size`: the largest size of each pool, one connection for each server thread |
| `AUTH_ISSUER` | `getnet-support-agents` | `auth_issuer`, the claim `iss` |
| `AUTH_AUDIENCE` | `getnet-support-api` | `auth_audience`, the claim `aud` |
| `AUTH_TOKEN_MINUTES` | `60` | `auth_token_minutes` |
| `CHAT_MODEL` | `gpt-6-luna` | `chat_model` |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | `embedding_model` |
| `HISTORY_MAX_MESSAGES` | `20` | `history_max_messages`, at least 4 |
| `RATE_LIMIT_PER_MINUTE` | `30` | `rate_limit_per_minute`, shared by `POST /chat` and `GET /chat/pending` |
| `TURN_WAIT_SECONDS` | `30` | `turn_wait_seconds` |
| `REQUEST_DEADLINE_SECONDS` | `40` | `request_deadline_seconds`: after this time from the start of the `route` node, the graph starts no optional step |
| `CONVERSATION_IDLE_HOURS` | `24` | `conversation_idle_hours` |
| `TICKET_EXPIRY_HOURS` | `24` | `ticket_expiry_hours` |
| `ACTION_EXPIRY_MINUTES` | `15` | `action_expiry_minutes` |
| `RAG_TOP_K` | `5` | `rag_top_k` |
| `RAG_MIN_RELEVANCE` | `0.50` | `rag_min_relevance`, a float from above 0 to 1 |
| `MODEL_TIMEOUT_SECONDS` | `30` | `model_timeout_seconds`, a float |
| `WEB_SEARCH_TIMEOUT_SECONDS` | `10` | `web_search_timeout_seconds`, a float |
| `METRICS_TOKEN` | empty | `metrics_token`: when set, `GET /metrics/prometheus` needs `Authorization: Bearer <value>`; when empty, the route is open |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | empty | `otel_exporter_otlp_endpoint`: the base URL of an OTLP HTTP collector; empty means no trace export |
| `LANGSMITH_TRACING`, `LANGSMITH_API_KEY` | unset | read by the LangSmith SDK |

The pools are the pool of `connection()`, the pool of the checkpointer of S08 and the turn connections of S12. The `db` service accepts 200 connections for them.

### Database schema, in `db/migrations/0001_schema.sql`

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE merchants (user_id text PRIMARY KEY);
CREATE TABLE terminals (
    terminal_id text PRIMARY KEY, user_id text NOT NULL REFERENCES merchants (user_id), model text NOT NULL,
    connection_status text NOT NULL CHECK (connection_status IN ('online', 'offline')), last_seen_at timestamptz NOT NULL
);
CREATE TABLE transactions (
    transaction_id text PRIMARY KEY, user_id text NOT NULL REFERENCES merchants (user_id), terminal_id text REFERENCES terminals (terminal_id),
    amount numeric(12, 2) NOT NULL, payment_method text NOT NULL CHECK (payment_method IN ('credit', 'debit', 'pix')),
    status text NOT NULL CHECK (status IN ('approved', 'declined')), error_code text, card_last4 text, created_at timestamptz NOT NULL
);
CREATE TABLE receivables (
    receivable_id text PRIMARY KEY, user_id text NOT NULL REFERENCES merchants (user_id), transaction_id text REFERENCES transactions (transaction_id),
    sale_date date NOT NULL, expected_deposit_date date NOT NULL, amount numeric(12, 2) NOT NULL,
    status text NOT NULL CHECK (status IN ('scheduled', 'paid'))
);
CREATE TABLE pending_actions (
    user_id text PRIMARY KEY, action_id uuid NOT NULL UNIQUE, kind text NOT NULL CHECK (kind IN ('technical_visit')),
    reason text NOT NULL, request_id uuid NOT NULL, created_at timestamptz NOT NULL, expires_at timestamptz NOT NULL
);
CREATE TABLE service_requests (
    protocol text PRIMARY KEY, user_id text NOT NULL, action_id uuid NOT NULL UNIQUE, kind text NOT NULL CHECK (kind IN ('technical_visit')),
    reason text NOT NULL, status text NOT NULL DEFAULT 'requested' CHECK (status IN ('requested')), created_at timestamptz NOT NULL
);
CREATE TABLE rag_chunks (
    chunk_id uuid PRIMARY KEY, url text NOT NULL, title text NOT NULL, content text NOT NULL, collected_at date NOT NULL,
    embedding vector(1536) NOT NULL, lexemes tsvector GENERATED ALWAYS AS (to_tsvector('portuguese', content)) STORED
);
CREATE TABLE rag_meta (key text PRIMARY KEY, value text NOT NULL);
CREATE TABLE pii_vault (
    user_id text NOT NULL, marker text NOT NULL, pii_type text NOT NULL CHECK (pii_type IN ('cpf', 'cnpj', 'email', 'phone')),
    encrypted_value text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (user_id, marker)
);
CREATE TABLE conversations (
    conversation_id uuid PRIMARY KEY, user_id text NOT NULL, started_at timestamptz NOT NULL, last_activity_at timestamptz NOT NULL
);
CREATE INDEX conversations_user_idx ON conversations (user_id, last_activity_at DESC);
CREATE TABLE request_metrics (
    request_id uuid PRIMARY KEY, conversation_id uuid NOT NULL REFERENCES conversations (conversation_id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('chat', 'human_service', 'handoff_summary')), route text,
    created_at timestamptz NOT NULL DEFAULT now(), latency_ms integer NOT NULL, input_tokens integer NOT NULL, output_tokens integer NOT NULL,
    cost_usd numeric(12, 6), steps jsonb NOT NULL, events jsonb NOT NULL DEFAULT '{}',
    outcome text NOT NULL DEFAULT 'ok' CHECK (outcome IN ('ok', 'error'))
);
CREATE INDEX request_metrics_conversation_idx ON request_metrics (conversation_id);
CREATE INDEX request_metrics_created_idx ON request_metrics (created_at);
CREATE TABLE tickets (
    ticket_id text PRIMARY KEY, conversation_id uuid NOT NULL REFERENCES conversations (conversation_id) ON DELETE CASCADE,
    status text NOT NULL CHECK (status IN ('open', 'closed')), trigger text NOT NULL CHECK (trigger IN ('merchant_request', 'supervisor')),
    reason text NOT NULL, route text NOT NULL, agents text[] NOT NULL, language text NOT NULL CHECK (language IN ('pt', 'en', 'es')),
    opened_at timestamptz NOT NULL DEFAULT now(), closed_at timestamptz,
    close_action text CHECK (close_action IN ('close', 'expired')), operator_note text, summary text, closed_by text
);
CREATE UNIQUE INDEX tickets_one_open_idx ON tickets (conversation_id) WHERE status = 'open';
CREATE TABLE ticket_messages (
    message_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, ticket_id text NOT NULL REFERENCES tickets (ticket_id) ON DELETE CASCADE,
    author text NOT NULL CHECK (author IN ('merchant', 'operator', 'agent')), body text NOT NULL, operator_id text,
    created_at timestamptz NOT NULL DEFAULT now(), delivered_at timestamptz
);
CREATE INDEX ticket_messages_ticket_idx ON ticket_messages (ticket_id, message_id);
CREATE TABLE rate_limits (user_id text PRIMARY KEY, window_start timestamptz NOT NULL, requests integer NOT NULL);
CREATE TABLE idempotency_keys (
    user_id text NOT NULL, key text NOT NULL, body_hash text NOT NULL, response jsonb,
    created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (user_id, key)
);
CREATE TABLE audit_log (
    audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, actor text NOT NULL, role text NOT NULL CHECK (role IN ('merchant', 'operator', 'analyst', 'admin')),
    action text NOT NULL CHECK (action IN ('ticket_read', 'trace_read', 'merchant_erased', 'action_executed')),
    target text NOT NULL, request_id uuid, created_at timestamptz NOT NULL DEFAULT now()
);
```

- `schema_migrations (version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())` is created by `migrate()`, not by a file. A schema change is a new file with the next number, never an edit of an applied file.
- `0002_rag_language.sql` has exactly these three statements: `ALTER TABLE rag_chunks DROP COLUMN lexemes;`, `ALTER TABLE rag_chunks ADD COLUMN config regconfig NOT NULL DEFAULT 'portuguese';` and `ALTER TABLE rag_chunks ADD COLUMN lexemes tsvector GENERATED ALWAYS AS (to_tsvector(config, content)) STORED;`. `0003_ticket_briefing.sql` has one: `ALTER TABLE tickets ADD COLUMN briefing text;`. `0004_merchant_handoff.sql` has one, which checks no stored row: `ALTER TABLE tickets ADD CONSTRAINT tickets_merchant_handoff CHECK (status = 'closed' OR trigger = 'merchant_request') NOT VALID;`.
- `user_id` is stored once for a conversation: a ticket and a metrics row reach it through `conversations`. `request_metrics.events` maps a `MetricsEvent` to its count. Only the account tables point to `merchants`. The tables that the application writes for a merchant have no such key: a unit test writes rows for a `unique_user_id` that is not in `merchants`. The checkpointer of S08 creates the tables of the conversation history. `service_requests` holds only requests that a confirmed proposal created.

### HTTP contract

| Route | Role | Owner | Request and response |
| --- | --- | --- | --- |
| `POST /chat` | `merchant` | S00 | `ChatRequest`, optional header `Idempotency-Key`; HTTP 200 `ChatResponse`; HTTP 409 for a key of a request that did not finish |
| `GET /chat/pending` | `merchant` | S00 | REQ-S00-39 |
| `GET /health` | none | S00 | REQ-S00-40 |
| `GET /operator/tickets?status=<status>` | `operator` | S16 | `{"tickets": [<ticket>]}`, with masked text |
| `GET /operator/tickets/{ticket_id}` | `operator` | S16 | the ticket detail, with PII restored; audit row `ticket_read` |
| `POST /operator/tickets/{ticket_id}/messages` | `operator` | S16 | `{"text": <1 to 4000 characters>}`; HTTP 201 `{"ticket_id": ..., "status": "open"}`; HTTP 409 for a ticket that is not open or whose waiting time passed `ticket_expiry_hours`; the route expires such a ticket |
| `POST /operator/tickets/{ticket_id}/close` | `operator` | S16 | `{"note": <1 to 4000 characters>}`; HTTP 200 the ticket detail, with PII restored; audit row `ticket_read`; HTTP 409 for a ticket that is not open |
| `GET /metrics/requests/{request_id}` | `analyst` | S14 | the metrics row: `request_id`, `conversation_id`, `user_id`, `kind`, `route`, `created_at`, `latency_ms`, `input_tokens`, `output_tokens`, `cost_usd`, `steps`, `events`, `outcome`; `steps[<step>]["models"]` is the list of the model names of the step |
| `GET /metrics/requests/{request_id}/trace` | `analyst` | S14 | `{"request_id": ..., "items": [{"tool": ..., "content": ..., "artifact": ...}]}`, with masked text; `tool` is the name of the tool of the result, or `supervisor` for a verdict record; audit row `trace_read` |
| `GET /metrics/conversations/{conversation_id}` | `analyst` | S14 | the totals and the requests of a conversation |
| `GET /metrics/summary?start=<ISO time>&end=<ISO time>` | `analyst` | S14 | the totals, latency percentiles and rates of a period |
| `GET /metrics/prometheus` | `Bearer METRICS_TOKEN` when set; none when empty | S14 | the Prometheus text format; HTTP 401 `{"detail": "Invalid or missing token"}` with `WWW-Authenticate: Bearer` for a missing or wrong token |
| `POST /admin/erasures` | `admin` | S13 | `{"user_id": ...}`; `admin.erase(user_id, <subject>)` inside the turn of the merchant; HTTP 204; HTTP 404 for an unknown merchant |

- A ticket object has the keys `ticket_id`, `user_id`, `status`, `trigger`, `reason`, `route`, `agents`, `language`, `opened_at`, `closed_at`, `closed_by`, `summary` and `briefing`. The ticket detail adds `messages`, a list of objects with `author`, `operator_id`, `text` and `created_at`, and `transcript`, the value of `graph.transcript`.
- `app/main.py` creates the FastAPI application `app`, with the middleware of `app/api/middleware.py`, the validation handler of REQ-S00-19 and the routers of `chat`, `health`, `operator`, `metrics` and `admin`. The server command is `uvicorn app.main:app --host 0.0.0.0 --port 8000`. The Compose service of the application is named `app`, listens on port 8000 and is published only on `127.0.0.1:8000`. The API has no login route: `python -m app.cli token` issues a token.
- The handlers of `POST /chat` and `GET /chat/pending` are `async def`, so a request that waits for its turn holds no server thread. Their steps live in synchronous functions that the handler gives to `run_in_threadpool` and to `gate.run_in_turn`. Their first parameter is the dependency `arrival_time`, an `async def` function that returns `datetime.now(UTC)`.

## Tests

Unit tests, without a model provider. They use the Postgres of `docker compose` after `python -m app.cli migrate`. The API tests replace every function that a route calls with a fake in the module that looks it up, so they stay valid when a package replaces its stub. The fake `run_in_turn` is `unittest.mock.AsyncMock(side_effect=<a synchronous function that returns work(*args)>)`.

`tests/common/` and `tests/test_repository_rules.py`:

- `test_req_s00_01_every_dependency_is_pinned`: `tomllib` reads `pyproject.toml`; every entry has `==`. `test_req_s00_02_every_package_has_one_layer`: the packages under `app/` and the names in `layers` are the same set, each one once. `test_req_s00_03_missing_required_setting_names_variable`: one case for each of the three variables. `test_req_s00_04_invalid_setting_names_variable_and_no_value`: one case for each rule; a public key of 31 bytes fails and one of 32 passes; a `HISTORY_MAX_MESSAGES` of 3 fails and one of 4 passes. `test_req_s00_05_defaults_apply_without_provider_keys`: the defaults of the table, with the three provider keys removed. `test_req_s00_60_settings_repr_hides_secrets`: the `repr` holds none of the three values and holds the value of `chat_model`. `test_req_s00_06_connection_commits_or_rolls_back`: a row of `pii_vault` for `unique_user_id` is visible after a block that ends, and absent after a block that raises. `test_req_s00_06_close_pool_then_new_connection_works`.
- `test_req_s00_07_migrate_applies_pending_files_once`: a temporary directory with two files that create tables with unique names; the second run returns an empty list. `test_req_s00_07_failed_file_rolls_back_and_keeps_earlier`. Both tests drop their tables and delete their versions. `test_req_s00_08_concurrent_migrate_applies_each_file_once`: two threads behind a `threading.Barrier`; the two results together hold each version once. `test_req_s00_09_schema_has_tables_and_constraints`: the 16 table names are a subset of the tables of the database; the cascade; the second open ticket is rejected, and accepted after the first one is closed; a second `pending_actions` row for a merchant and a second `service_requests` row for an `action_id` are rejected. `test_req_s00_59_new_migrations_keep_existing_rows`: in a schema with a unique name, the test runs the text of `0001_schema.sql`, inserts one chunk and one ticket, then runs the texts of the two other files in order; the chunk has `config` `portuguese` and a `lexemes` value that is not empty, the ticket has a null `briefing`, and a chunk inserted with `config` `english` gets English lexemes. After the text of the fourth file, a stored open ticket with the trigger `supervisor` closes, and the insert of a new one fails. The test drops its schema. `test_req_s00_10_env_example_lists_every_setting`: every variable name of the settings table is in the file; no line assigns `PII_ENCRYPTION_KEY`, `AUTH_PRIVATE_KEY`, `AUTH_PUBLIC_KEY` or `METRICS_TOKEN`. `test_req_s00_11_db_service_contract`: `yaml` reads `docker-compose.yml`; the values of the requirement, and the volume list of the service has one entry.
- `test_req_s00_12_log_line_has_request_id`: inside a scope, the bound id; outside it, the id of `extra`; without both, `null`. One `logger.info` call writes one line to stdout. `test_req_s00_13_request_scope_binds_and_restores`: also in a thread started with `contextvars.copy_context().run`. `test_req_s00_14_local_today_follows_timezone`: with `monkeypatch` setting the constant to `Pacific/Kiritimati` and then to `Pacific/Pago_Pago`, the two dates differ. `test_req_s00_15_guard_prompt_keeps_prompt_and_leak_is_detected`: `guard_prompt` returns the same text; a text with 12 consecutive words of it, in another letter case and with line breaks between the words, is leaked; a text with 11 of them is not, and 12 words of a prompt that was not kept are not. `test_req_s00_16_tool_failure_hides_error_message`: `tool_failure("search_web", RuntimeError("secret detail"), "request-1")`; the log has `RuntimeError` and not `secret detail`. `test_req_s00_47_packages_export_interface_names`: for each package, `__all__` equals the names of the Interface. `test_req_s00_48_comments_are_rejected`, `test_req_s00_48_type_directives_are_rejected`: the detector reads comment tokens with `tokenize`; a `#` inside a string and a `# noqa: E501 - long url` pass.
- `test_req_s00_49_async_only_in_allowed_files`: an `async def` in `app/rag/` or `tests/api/` fails; the same text in `app/gate/` or `app/api/middleware.py` passes. `test_req_s00_50_async_handler_calls_only_allowed_functions`: `time.sleep(1)`, `accounts.user_exists(...)` and `worker.run_in_turn(...)` fail; the four allowed forms pass; a call in a decorator or in a parameter default does not count. `test_req_s00_51_skips_are_rejected`, `test_req_s00_52_init_files_hold_only_the_contract`: both read the syntax tree with `ast`, each with a positive case and a counter-proof. `test_req_s00_56_scripted_model_records_calls_and_accepts_tools`, `test_req_s00_56_unique_user_id_is_new_for_each_call`. `test_req_s00_57_fixed_texts_and_plans_are_complete`: 14 kinds with 3 languages each; each of the 42 texts is equal to a copy in the test; `format` with the values of the kind leaves no brace, and a missing value raises `KeyError`.

`tests/test_requirements.py`, with the check written as a function that takes the spec texts and the test names:

- `test_req_s00_53_spec_with_tests_needs_every_requirement`: a spec with two ids and one test fails and names the other id; with both tests it passes; a spec without any test passes; an id of another spec inside the file does not count. `test_req_s00_53_repository_requirements_have_tests`: the check on the real `specs/` and `tests/`. `test_req_s00_53_marked_test_counts`: a function with `@pytest.mark.integration` in a temporary file covers its id. `test_req_s00_54_unknown_requirement_in_test_name_fails`. `test_req_s00_54_duplicate_requirement_line_fails`: a spec text with two lines of one id fails, and the same id in a line of the section Tests does not count. `test_req_s00_55_all_specs_option_fails_spec_without_tests`: the same input as the third case above fails with the option.

`tests/api/`:

- `test_req_s00_17_every_response_has_request_id`: HTTP 200, 404, 413 and 422 responses; the handler sees the same id in `current_request_id()`; the fake `trace_request` receives the id and the method, the fake `set_status` receives the status and the route template: `/metrics/requests/{request_id}` for a request to `/metrics/requests/123.456.789-09`, sent to a FastAPI application of the test that has the middleware and a route with that template, and `None` for an unknown path; neither fake receives a text that holds `123.456.789-09`, and neither is called for `GET /health`. `test_req_s00_20_each_response_is_counted_once`: the fake `observe_http` receives 200 and 404. `test_req_s00_18_declared_large_body_gets_413`, `test_req_s00_18_streamed_large_body_gets_413`: 16385 bytes fail and 16384 bytes pass; `verify_token` is not called. `test_req_s00_19_validation_error_never_repeats_input`: a message of 4001 characters, a `user_id` that is a number and a body that is not JSON.
- `test_req_s00_21_bad_token_gets_401`, `test_req_s00_22_role_outside_route_gets_403`: the three 401 cases with the header; a role inside the list reaches the handler with the `Principal`. `test_req_s00_24_blank_or_long_message_gets_422`: white space only and 4001 characters fail, and `user_exists` is not called; 4000 characters with spaces around them pass, and `graph.run` receives the stripped text. `test_req_s00_23_token_of_another_merchant_gets_403`: `user_exists` is not called. `test_req_s00_25_unknown_user_gets_404`, `test_req_s00_26_rate_limit_gets_429_with_retry_after`: with `check_rate` returning `12`; `run_in_turn` is not called.
- `test_req_s00_27_stored_response_is_replayed`: before the turn, and `claim` inside the turn returns it when `replay` returned `None`; the text is restored; `graph.run`, `graph.resume` and `metrics.save` are not called. `test_req_s00_28_key_with_another_body_gets_422`. `test_req_s00_29_response_is_remembered_before_restore`: `claim` runs before `active_ticket`; `remember` receives the masked text; without the header, `replay`, `claim` and `remember` are not called. `test_req_s00_58_unfinished_key_gets_409`: `claim` raises `gate.Unfinished`; the body is exact, and `active_ticket`, `graph.run`, `graph.resume` and `remember` are not called. `test_req_s00_30_busy_turn_gets_503`, `test_req_s00_30_unavailable_gate_gets_503`: `graph.run` is called only inside the fake `run_in_turn`. `test_req_s00_31_expired_ticket_is_closed_before_the_agents_answer`: the expiry event receives the fixed text; `fixed` receives `language` and no model; `resolve` receives `None`; counter-proof with `is_expired` false. `test_req_s00_32_graph_receives_masked_message_and_context`, `test_req_s00_33_open_ticket_stores_message_and_acknowledges`: with `leave_handoff` false. `test_req_s00_33_merchant_leaves_the_human_service`: with `leave_handoff` true, `merchant_close` carries the fixed notice, `add_event` receives `handoff_left`, no message event runs, the response is the notice once with a null `ticket_id` and `attended_by` `agent`, and a next request reaches `graph.run`. `test_req_s00_33_only_the_active_protocol_allows_exit`: with `GN-20261213-AA11BB22` open, a message that names `gn-20261212-ab12cd34`, `nºGN-20261212-AB12CD34`, `_GN-20261212-AB12CD34_` or both protocols never calls `leave_handoff` or send `merchant_close`. The route stores the masked message for the attendant, returns `handoff_ack` and the active ticket id, and emits no `handoff_left`. With only `gn-20261213-aa11bb22`, the predicate receives the masked message once and a true result closes the active ticket. Only `resume` runs in these cases.
- `test_req_s00_34_pending_messages_come_before_the_answer`: two pending messages and a result give three parts in order; an empty result and no pending message give an empty `response`. `test_req_s00_35_delivery_mark_is_last`: the call order `remember`, `restore`, `mark_delivered`; when `restore` raises, `mark_delivered` is not called. `test_req_s00_36_failure_gets_503_and_error_metrics`: when `graph.run`, `graph.resume`, `remember`, `restore` or `mark_delivered` raises; the log has `chat_failed` without the exception text. `test_req_s00_36_failed_error_metrics_keep_the_503`: `save` raises for the outcome `error`, the response is still HTTP 503, and the log has `metrics_save_failed`. `test_req_s00_36_failure_cancels_the_proposal_of_the_request`: `restore` raises and the fake `pending` returns a proposal with the id of the request, so `cancel` is called; with the id of another request, it is not. `test_req_s00_36_failure_before_conversation_saves_no_metrics`.
- `test_req_s00_37_metrics_row_is_saved`, `test_req_s00_37_metrics_failure_keeps_the_response`, `test_req_s00_38_chat_log_has_no_message_text`. `test_req_s00_39_pending_route_delivers_once`: the call order; the subject of the token is the merchant, and a `user_id` in the query text changes nothing; the `ticket_id` and `attended_by` of both states; the 404, 429 and 503 cases. `test_req_s00_40_health_reports_database`: both states; the body has no exception text. `test_req_s00_41_start_checks_keys_and_sets_up_graph`, `test_req_s00_42_shutdown_closes_pools`: with fakes for `graph`, `gate`, `tracing` and `supervisor.model_name`, and the call order of both lists; without `TAVILY_API_KEY` the start fails and names it; with an empty `metrics_token` the log has `metrics_token_missing`, and with a value it does not.

`tests/test_cli.py`, with fakes: `test_req_s00_43_migrate_seed_and_ingest_commands`, `test_req_s00_44_keys_prints_four_valid_lines` (with an empty environment; `Fernet` accepts the first value, the two keys are those of the fake `new_key_pair`, and the token has at least 43 characters), `test_req_s00_45_token_prints_only_the_token` (the fake `issue_token` receives the key of the environment; without `AUTH_PRIVATE_KEY` the command fails and names it), `test_req_s00_46_reset_and_purge_call_admin` (`purge --days 0` exits with an error and calls nothing).

## Acceptance

```bash
docker compose up -d --wait db
uv run --env-file .env python -m app.cli migrate
uv run ruff check .
uv run ruff format --check .
uv run lint-imports
uv run basedpyright
uv run --env-file .env pytest -q
```

All commands pass. A second `migrate` prints nothing.

## Out of scope

- The behavior of the stub packages, and the routes of `operator.py`, `metrics.py` and `admin.py`. The `Dockerfile` and the other services of `docker-compose.yml`, which belong to S09, and the monitoring services of `ops/compose.monitoring.yml`, which belong to S20. A login route and an identity provider.
- Exactly-once delivery for a request without `Idempotency-Key`, when the database fails between two writes of the request. With the key, a repeat of a request that did not finish gets HTTP 409 and runs nothing for 24 hours; the client sends the message again with a new key. Without it, the API delivers at least once: a failure between `gate.remember` and `handoff.mark_delivered` can deliver a pending message again, and a failure between `handoff.add_message` and `gate.remember` can store a message for the operator again. No message is lost. A controlled error for a failure of `GET /chat/pending` after its turn started, and a metrics row for a request that fails before its conversation is resolved. A rollback of a migration. A new file changes the schema forward.

## Measured facts

- `uv lock` resolves 90 packages for Python 3.12 with the dependencies of this spec. With a line `[ref:<token>]` at the start of every system prompt, 264 and 264 of 273 evaluation cases passed. Without the line, 273, 268 and 267 passed. So `guard_prompt` does not change a prompt.
- Import Linter 2.17 keeps both contracts on a stub tree with the seven layers and the imports that the specs need. An import from `knowledge` to `support`, or from `actions` to `handoff`, breaks the layer contract. A pure ASGI middleware that sets a context variable before it calls the application: a `def` handler, a function run by `run_in_threadpool` and the node threads of a LangGraph 1.3.0 graph all read the value.
- `HTTPException(413)` raised from the wrapped `receive` of that middleware gives HTTP 413 in `def` and in `async def` handlers. Returning an empty body instead gives HTTP 422. FastAPI 0.166.0 reads the JSON body before the dependencies: a request without a token gets HTTP 401 with an invalid field, and HTTP 422 with a body that is not JSON. A synchronous handler for `RequestValidationError` works. Each item of `errors()` has `loc` and `msg`, and `msg` held no input value for a short text, a long text, a wrong type and a JSON error. `Annotated[str | None, Header(min_length=1, max_length=64)]` on the parameter `idempotency_key` reads `Idempotency-Key`. A key of 65 characters gives the location `header.idempotency-key`. `StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)` strips first: white space only fails with `string_too_short`, and 4000 characters between spaces pass.
- PostgreSQL 17: `pg_try_advisory_lock(hashtextextended(<text>, 0))` returns false in a second session and true again in the session that holds the lock, so a turn needs its own connection. Closing the connection releases the lock. `psycopg` 3.3.10 runs a file with several statements in one `execute` call without parameters. `ConnectionPool` takes `max_size` and has `close()`. Give `min_size` explicitly, at most `max_size`: the default `min_size` is 4, and a `max_size` below it raises `ValueError`. The `db` image accepts 100 connections by default, fewer than three pools of 40. The image `python:3.12-slim-bookworm` has the zone `America/Sao_Paulo` without the `tzdata` package.
- `GenericFakeChatModel` raises `NotImplementedError` when an agent binds tools. A subclass whose `bind_tools` returns `self`, with a field `calls` that `_generate` fills, works with `create_agent`. With `pythonpath = ["."]` and `--import-mode=importlib`, test files with the same name in different folders are collected. A lifespan written with `contextlib.contextmanager` fails with `TypeError`. `pg_isready` without `-h` reports ready while the image still runs its first start. With `interval: 1s`, a service that waits for `service_healthy` starts after 2 seconds instead of 31. Ruff 0.17.5 formats the Python code blocks of Markdown files, so `specs` is excluded.
