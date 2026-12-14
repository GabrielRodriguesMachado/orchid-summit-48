# S13 — Conversations and retention

## Purpose

Each request of a merchant belongs to a conversation, which sets the memory of the agents: after `conversation_idle_hours` without activity, a new conversation starts with an empty history, and an open ticket keeps its conversation alive. An administrator erases the data of one merchant with `POST /admin/erasures`, and an operator of the system deletes old data with `python -m app.cli purge --days N`.

## Owned files

- `app/conversations/`
- `app/api/admin.py`
- `tests/conversations/`
- `tests/api/test_admin.py`

## Requirements

### Conversations

- **REQ-S13-01** Without `pinned_conversation_id`, `resolve` returns the id of the merchant's conversation with the latest `last_activity_at` when that instant is within `conversation_idle_hours` hours of now. Otherwise it inserts a new conversation, with both instants now, and returns its id. The limit counts from the last activity, not from the start.
- **REQ-S13-02** With `pinned_conversation_id`, `resolve` returns that conversation whatever its age. When the conversation does not exist or belongs to another merchant, it raises `ValueError` and changes no row.
- **REQ-S13-03** `resolve` sets `last_activity_at` of the returned conversation to now, in the same transaction as the lookup. The returned id is the UUID as text.
- **REQ-S13-04** Two merchants never share a conversation.
- **REQ-S13-05** `resolve` logs `conversation_resolved` with `conversation_id` and the flag `new_conversation`.
- **REQ-S13-06** `conversation_ids` returns every conversation id of the merchant, oldest `started_at` first.
- **REQ-S13-07** `delete_user` deletes the conversations of the merchant. The schema deletes their tickets, ticket messages and metrics rows. The rows of other merchants stay.
- **REQ-S13-08** `stale(before)` returns one `(user_id, conversation_id)` pair, oldest `last_activity_at` first, for each conversation whose `last_activity_at` is before `before`, that has no ticket with status `open`, and that has no ticket message with `delivered_at` null and `created_at` on or after `before`. It changes no row.
- **REQ-S13-15** `is_stale(conversation_id, before)` is true when that conversation meets the rule of REQ-S13-08 now, and false otherwise, also for an unknown id.
- **REQ-S13-14** `delete(conversation_ids)` deletes the conversations of the given ids; the schema deletes their tickets, ticket messages and metrics rows. An unknown id changes nothing.

### Erasure and purge

- **REQ-S13-09** `erase(user_id, actor)` calls, in this order: `graph.clear_history` for each id of `conversations.conversation_ids(user_id)`, `conversations.delete_user`, `pii.delete_user`, `accounts.delete_requests`, `gate.reset` and `auth.audit(actor, "admin", "merchant_erased", user_id)`. `graph.clear_history` also deletes a saved pause of S08, and nothing resumes it. When a step raises, the later steps do not run and the error propagates.
- **REQ-S13-10** `purge(days)` uses `before = datetime.now(UTC) - timedelta(days=days)`. First, for each ticket of `handoff.overdue()`, it calls `asyncio.run(gate.run_in_turn(<user_id of the ticket>, ...))` with a function that reads the ticket again and, when the ticket is still open and `is_expired` is true, calls `graph.resume(ServiceEvent("expiry", ticket_id, notice=personality.fixed("ticket_expired", "", language=<language of the brief>, ticket_id=ticket_id, hours=<ticket_expiry_hours>)), RequestContext(<user_id>, str(uuid4()), <conversation of the ticket>))`, so an abandoned ticket stops pinning its conversation and its saved pause ends. When `run_in_turn` raises `gate.Busy`, the ticket stays for a later run. Then it handles each pair of `conversations.stale(before)` by REQ-S13-16, then calls `pii.purge(before)`, `auth.purge(before)` and `gate.purge()`. It returns `{"conversations": <number of deleted conversations>, "vault_rows": ..., "audit_rows": ..., "idempotency_keys": ...}` with the results of those calls.
- **REQ-S13-16** For each pair, `purge` calls `asyncio.run(gate.run_in_turn(user_id, purge_conversation, conversation_id, before))`. Inside the merchant's turn, `purge_conversation` returns false and changes nothing when `conversations.is_stale(conversation_id, before)` is false. Otherwise it calls `graph.clear_history(conversation_id)`, then `conversations.delete([conversation_id])`, and returns true. When `run_in_turn` raises `gate.Busy`, the conversation stays for a later run and `purge` continues. Another error propagates; the conversations before it stay deleted, and a new run handles the others.
- **REQ-S13-11** `POST /admin/erasures` requires the role `admin` through `require_role("admin")` of `app/api/security.py`. When `accounts.user_exists(user_id)` is false, the response is HTTP 404 `{"detail": "Unknown user_id"}` and nothing is erased.
- **REQ-S13-12** Otherwise the route runs `erase(user_id, <subject of the token>)` inside `gate.run_in_turn(user_id, ...)` and answers HTTP 204 with an empty body.
- **REQ-S13-13** When `run_in_turn` raises `gate.Busy`, the response is HTTP 503 `{"detail": "A previous message is still being processed"}` with `Retry-After: 5`. When it raises `gate.Unavailable`, the response is HTTP 503 `{"detail": "Service unavailable"}`. In both cases `erase` does not run.

## Interface

```python
# app.conversations
def resolve(user_id: str, *, pinned_conversation_id: str | None = None) -> str: ...
def conversation_ids(user_id: str) -> list[str]: ...
def delete_user(user_id: str) -> None: ...
def stale(before: datetime) -> list[tuple[str, str]]: ...
def is_stale(conversation_id: str, before: datetime) -> bool: ...
def delete(conversation_ids: Sequence[str]) -> None: ...
# app.api.admin, next to `router = APIRouter(prefix="/admin")`
def erase(user_id: str, actor: str) -> None: ...
def purge(days: int) -> dict[str, int]: ...
def purge_conversation(conversation_id: str, before: datetime) -> bool: ...
```

- The `# app...` lines are headings of this document. The code has no comments.
- Table `conversations (conversation_id, user_id, started_at, last_activity_at)` of S00. `stale` and `is_stale` read `tickets` and `ticket_messages` in SQL; `app.conversations` imports no other package. A merchant message is stored with `delivered_at` set, so only an operator or agent message that the merchant did not receive, created on or after `before`, keeps a conversation.
- `purge` is synchronous and runs in the command line, outside an event loop, so `asyncio.run` starts each turn. Inside the turn, no request of the merchant can reactivate the conversation or open a ticket in it.
- S16 sets `last_activity_at` of the ticket's conversation to now in the transaction that closes or expires a ticket. So the idle limit of `resolve` and the rule of `stale` count from the end of the human service. A ticket that `purge` expires gives its conversation a new activity, so a later run deletes that conversation, after the merchant could read the notice.
- The SQL compares instants in the database with `now() - make_interval(hours => %s)`, with `get_settings().conversation_idle_hours` as the parameter. A new id is `gen_random_uuid()`.
- The request body of `POST /admin/erasures` is the Pydantic model `ErasureRequest` with `user_id: str`. The handler is `async def` and its body calls only `run_in_threadpool(accounts.user_exists, ...)`, `gate.run_in_turn(user_id, erase, user_id, principal.subject)` and `HTTPException(...)`. The decorator sets `status_code=204`, and the handler returns `None`.
- `app/api/admin.py` imports `asyncio` and `accounts`, `auth`, `conversations`, `gate`, `graph`, `handoff`, `personality` and `pii` as packages and calls them through those names, so a test replaces a function on the package module.
- Callers: the API of S00 calls `resolve`. `python -m app.cli reset` calls `erase(user_id, actor="cli")`, and `python -m app.cli purge --days N` calls `purge(N)`. The evaluation of S17 resets a merchant copy with `POST /admin/erasures`.

## Tests

Unit tests in `tests/conversations/` run against the Postgres of `docker compose`. Each test uses `unique_user_id` and calls `delete_user` at the end. To move time, a test updates the instants of its own rows. A test of `stale` sets the instants of its rows to `1999-01-01`, calls `stale(datetime(2000, 1, 1, tzinfo=UTC))` and keeps only the returned pairs of its own merchant, so it never touches rows of other tests. `tests/api/test_admin.py` uses fakes for every function that `admin.py` calls, and the fake `run_in_turn` of S00.

- `test_req_s13_01_same_conversation_within_idle_limit`: two calls give one id; after the row is aged by 23 hours, the id stays.
- `test_req_s13_01_new_conversation_after_idle_limit`: after 25 hours, a new id and two rows; with `get_settings` replaced to give 2 hours, 3 hours give a new id and 1 hour does not.
- `test_req_s13_02_pinned_conversation_ignores_age`: a conversation aged by 30 hours is returned with the pin and replaced without it. Counter-proof: the pin of another merchant's conversation, or of a random UUID, raises `ValueError` and leaves `last_activity_at` unchanged.
- `test_req_s13_03_resolve_updates_last_activity`: `last_activity_at` moves to now; `uuid.UUID` accepts the result.
- `test_req_s13_04_merchants_do_not_share`: two merchants get two ids.
- `test_req_s13_05_log_has_new_conversation_flag`: with `caplog`, `true` for the first call and `false` for the second.
- `test_req_s13_06_conversation_ids_oldest_first`: three conversations created with distinct `started_at` come back in order; another merchant's id is absent.
- `test_req_s13_07_delete_user_cascades`: with a ticket, a ticket message and a metrics row inserted by the test, `delete_user` removes them all; the conversation of another merchant stays.
- `test_req_s13_08_stale_skips_open_tickets_and_recent_activity`: of five old conversations, one without a ticket, one with an `open` ticket, one with a `closed` ticket, one with a `closed` ticket and an operator message with `delivered_at` null and `created_at` of now, and one with a `closed` ticket and an operator message with `delivered_at` null and `created_at` of `1999-01-01`, `stale` returns the pairs of the first, the third and the fifth, with the merchant's `user_id`, oldest first, and not a conversation of now; after the test sets `delivered_at` of the fourth, the fourth is returned too; the table keeps all rows.
- `test_req_s13_15_is_stale_rechecks_one_conversation`: true for an old conversation without tickets and for one whose only undelivered message is from `1999-01-01`; false after its `last_activity_at` moves to now, for a conversation with an open ticket, for one with an undelivered message of now, and for a random UUID.
- `test_req_s13_09_erase_calls_in_order`: the fakes record `clear_history` for each of two ids, then the five calls, with the audit arguments `(actor, "admin", "merchant_erased", user_id)`; when `pii.delete_user` raises, `accounts.delete_requests`, `gate.reset` and `auth.audit` are not called.
- `test_req_s13_10_purge_counts_and_order`: with `datetime` fixed, `before` is now minus `days`; the fake `overdue` returns one ticket, and inside the fake turn of its merchant `graph.resume` receives the `expiry` event with the text of `fixed("ticket_expired", "", language=<its brief language>, ticket_id=..., hours=...)` and a context with the user, a new request id and the conversation of the ticket, before `stale` runs, and `handoff.expire` is not called; the fake `stale` returns two pairs, the fake `purge_conversation` returns true for one and false for the other, and the counts are 5, 3 and 7; the result is `{"conversations": 1, "vault_rows": 5, "audit_rows": 3, "idempotency_keys": 7}`, with `pii.purge` after both pairs.
- `test_req_s13_16_each_conversation_in_its_turn`: `run_in_turn` receives the `user_id` of each pair; with `is_stale` false, `clear_history` and `delete` are not called; with true, `clear_history` runs before `delete([id])`; when `run_in_turn` raises `gate.Busy` for the first pair, the second is still handled; when `clear_history` raises, `delete`, `pii.purge`, `auth.purge` and `gate.purge` are not called.
- `test_req_s13_14_delete_removes_given_ids`: of two conversations of one merchant, each with a ticket, a ticket message and a metrics row, `delete([<first id>, <random UUID>])` removes the first with its rows and keeps the second.
- `test_req_s13_11_admin_role_and_unknown_merchant`: a `merchant` or `operator` token gets 403; an unknown merchant gets 404 and `run_in_turn` is not called.
- `test_req_s13_12_erasure_runs_in_turn`: HTTP 204 with an empty body; `run_in_turn` received the `user_id`; `erase` received the subject of the token as `actor`.
- `test_req_s13_13_busy_or_unavailable_gate_gets_503`: both cases, with the header of the first; `erase` is not called.

## Acceptance

```bash
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run --env-file .env pytest -q tests/conversations tests/api/test_admin.py tests/test_repository_rules.py tests/test_requirements.py
```

## Out of scope

- The stored history, service pause and summary: the graph of S08 keeps them for each conversation id.
- A summary of a previous conversation when a new one starts.
- Erasure of the account rows (`merchants`, `terminals`, `transactions`, `receivables`) and of the audit rows.
- A scheduled purge: an operator of the system runs the command.
- A purge of metrics rows of a conversation that is still active.
- An undelivered ticket message older than the retention period is deleted with its conversation.

## Measured facts

- PostgreSQL 17 with `psycopg` 3.3.10: `make_interval(hours => %s)` accepts a parameter, and `uuid` columns come back as `uuid.UUID`.
- From a synchronous function outside an event loop, `asyncio.run` of a coroutine that awaits `run_in_threadpool` works three times in a row, and the thread sees the context variables of the caller.
- FastAPI 0.166.0: a route with `status_code=204` whose `async def` handler returns `None` answers HTTP 204 with an empty body.
