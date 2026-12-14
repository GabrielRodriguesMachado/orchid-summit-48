# S12 — Gate

## Purpose

The API admits the requests of a merchant through Postgres only: one request of a merchant runs at a time, in arrival order inside one server process, each merchant has a limit of requests per minute, and a client that repeats a request with the same `Idempotency-Key` gets the stored response without a second run. A key is claimed before the request has any effect, so a repeat of a request that did not finish never runs again. A request that waits for its turn holds no server thread, and a lost database connection never leaves a merchant locked.

## Owned files

- `app/gate/`
- `tests/gate/`

## Requirements

### Turn

- **REQ-S12-01** When no other turn of the merchant is held, `run_in_turn(user_id, work, *args)` runs `work(*args)` in a thread that is not the thread of the event loop, with a copy of the caller's context, and returns its result. When `work` raises, `run_in_turn` raises the same exception.
- **REQ-S12-02** The turn of a merchant is the session advisory lock `pg_try_advisory_lock(hashtextextended('turn:' || user_id, 0))`, taken on a connection of the turn pool. While one call holds the turn of a merchant, a second call for the same merchant does not start its work. A call for another merchant does not wait.
- **REQ-S12-03** Before it tries the Postgres lock, a call acquires the `asyncio.Lock` of the merchant in `TURN_QUEUES`, and it releases that lock after the Postgres lock is released. So the calls of one merchant in one process take the turn in arrival order. Between processes, only the Postgres lock applies.
- **REQ-S12-04** `TURN_QUEUES` holds an entry for a merchant only while at least one call of that merchant holds or waits for its `asyncio.Lock`. The last call to leave removes the entry, also after `Busy`, an exception or a cancel.
- **REQ-S12-05** A call that does not get the lock returns the connection to the pool and tries again after `TURN_RETRY_SECONDS`, with `asyncio.sleep`. Between two attempts it holds no thread and no connection, and it never blocks the event loop.
- **REQ-S12-06** The first attempt always runs once the `asyncio.Lock` is held. The wait for the `asyncio.Lock` counts in `turn_wait_seconds`. When `turn_wait_seconds` have passed since the call started and the turn is not taken, `run_in_turn` raises `Busy`, and `work` is not called.
- **REQ-S12-07** After the work thread ends, normally or with an exception, `run_in_turn` runs `pg_advisory_unlock_all()` on the turn connection and returns it to the pool.
- **REQ-S12-08** When the release raises `psycopg.Error`, `run_in_turn` logs the warning `gate_release_failed` with `user_id` and `error_type`, closes the connection, and still returns the result of the work or raises its exception.
- **REQ-S12-09** When the task of `run_in_turn` is cancelled while it waits, it holds neither lock afterwards, also when the cancel arrives during an attempt that takes the lock. When it is cancelled while the work runs, it keeps the lock until the work thread ends, then releases the lock and raises `asyncio.CancelledError`.
- **REQ-S12-10** When a call got the turn after at least one retry, it logs `gate_wait` with `user_id` and `waited_ms`. A call that got the turn at the first attempt does not log it.
- **REQ-S12-11** The turn pool is a `psycopg_pool.ConnectionPool` of its own, with autocommit connections and `max_size` equal to `database_pool_size`, created at the first call and never at import. `close()` closes it, and the next call creates a new one.
- **REQ-S12-12** When an attempt raises `psycopg.Error`, including `psycopg_pool.PoolTimeout`, `run_in_turn` raises `Unavailable`. An attempt waits for a free pool connection for `max(0.001, <time left of turn_wait_seconds>)` seconds: `psycopg_pool` raises `PoolTimeout` for a timeout of zero before it looks at the idle connections, and the first attempt of REQ-S12-06 must still take an idle connection when no time is left.

### Rate limit

- **REQ-S12-13** `check_rate(user_id)` counts the call in one atomic `INSERT ... ON CONFLICT DO UPDATE` statement on `rate_limits`. A window of `RATE_WINDOW_SECONDS` starts at the first call of the merchant, or at the first call after the window ended, with the count 1.
- **REQ-S12-14** When the count of the window is at most `rate_limit_per_minute`, `check_rate` returns `0`. Otherwise it returns the whole seconds left in the window, rounded up and at least `1`. A refused call still counts. Another merchant has its own window.

### Idempotency

- **REQ-S12-22** A row of `idempotency_keys` is live when it was created less than `IDEMPOTENCY_HOURS` ago, with or without a `response`. Every function of this section treats a row that is not live as missing. A key never runs a request twice: a live row without a `response` makes `claim` raise `Unfinished`, because the first try may have stored an effect before it failed, and a second run could repeat that effect or answer another moment of the conversation. The client decides to send the message again with a new key.
- **REQ-S12-15** `replay(user_id, key, body_hash)` returns the stored `response` of the live row of the same merchant and key when it has the same `body_hash` and a `response`. Otherwise it returns `None`, also for a live row without a response.
- **REQ-S12-16** When the live row has another `body_hash`, `replay` and `claim` raise `KeyConflict`.
- **REQ-S12-21** `claim(user_id, key, body_hash)` runs one transaction. Its caller holds the turn of the merchant, so two claims of one merchant never run together. With a live row and the same hash, it returns the stored `response`, or raises `Unfinished` when the `response` is `NULL`. Without a live row, it stores the key and the hash with `response` `NULL` and `created_at` now, replacing an older row, and returns `None`.
- **REQ-S12-17** `remember(user_id, key, body_hash, response)` stores the response in the row of the merchant and key, and inserts the row when it is missing.
- **REQ-S12-18** `reset(user_id)` deletes the `rate_limits` and `idempotency_keys` rows of the merchant and of no other merchant.
- **REQ-S12-19** `purge()` deletes the `idempotency_keys` rows of every merchant created `IDEMPOTENCY_HOURS` or more ago, and returns their number. A younger row stays, with or without a response.

### Failures

- **REQ-S12-20** When `check_rate`, `replay` or `claim` meets `psycopg.Error`, it raises `Unavailable`. The message of every `Unavailable` is `<operation> failed: <class name of the error>`, with the operation `turn`, `rate`, `replay` or `claim`, and never holds the database URL or a value.

## Interface

```python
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
TURN_RETRY_SECONDS = 0.2
TURN_QUEUES: dict[str, tuple[asyncio.Lock, int]]
RATE_WINDOW_SECONDS = 60
IDEMPOTENCY_HOURS = 24
```

- `T` is a `TypeVar`. The three constants and `TURN_QUEUES` live in `app/gate/admission.py` and are not exported. `TURN_QUEUES` maps a `user_id` to its `asyncio.Lock` and the number of calls that hold or wait for it. A call waits with `asyncio.wait_for(lock.acquire(), timeout=<time left>)`. `run_in_turn` and its helpers are the only `async` code of the package; `app/gate/` is one of the places where `AGENTS.md` allows it.
- The work and every attempt run through `run_in_threadpool` of `starlette.concurrency`. The turn pool: `ConnectionPool(<database_url>, min_size=0, max_size=<database_pool_size>, kwargs={"autocommit": True}, open=True)`. An attempt takes a connection with `getconn(timeout=max(0.001, <time left>))`.
- Uses from `app.common`: `get_settings` (`database_url`, `database_pool_size`, `turn_wait_seconds`, `rate_limit_per_minute`), `connection`, `get_logger`. The rate limit and the idempotency functions use `connection()`, not the turn pool.
- Tables of S00: `rate_limits (user_id, window_start, requests)` and `idempotency_keys (user_id, key, body_hash, response, created_at)`. `response` is `jsonb` and accepts `NULL`; it is written with `psycopg.types.json.Jsonb`.
- Callers: `POST /chat` and `GET /chat/pending` (S00) call `check_rate` before the turn; `POST /chat` calls `replay` before the turn, `claim` as the first step inside the turn, and `remember` when the response is built, as S00 tells; it answers `Unfinished` with HTTP 409. The operator `POST` routes (S16) and the erasure route (S13) use `run_in_turn` without the rate limit. `admin.erase` calls `reset`, `admin.purge` calls `purge`, and the shutdown calls `close`.

## Tests

Tests in `tests/gate/`, against the Postgres of `docker compose`. Each test uses `unique_user_id` and calls `reset` at the end. Replace `get_settings` with `monkeypatch.setattr` on `app.gate.admission`, with `dataclasses.replace` of the real settings. The tests of `run_in_turn` are `async def` with `@pytest.mark.anyio`. A work that holds the turn waits for a `threading.Event`, so the test decides when it ends. A helper in `tests/gate/conftest.py` finds the backend of a held turn: `SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND objsubid = 1 AND ((classid::bigint << 32) | objid::bigint) = hashtextextended('turn:' || %s, 0)`.

- `test_req_s12_01_work_runs_in_a_thread_with_context`: the result returns; the thread differs from the loop thread; a context variable set by the caller is read inside the work. `test_req_s12_01_work_exception_is_raised`: the same exception class, and the lock is free afterwards.
- `test_req_s12_02_second_call_waits_for_the_first`: with a holder, a second call of the same merchant has not started after 0.5 s and starts after the holder ends. `test_req_s12_02_other_merchant_does_not_wait`: the counter-proof, under 0.2 s.
- `test_req_s12_03_calls_run_in_arrival_order`: four calls of one merchant, started 10 ms apart, with work of 50 ms that appends its index; the order is 0, 1, 2, 3 in 20 of 20 rounds of one test.
- `test_req_s12_04_queue_entry_is_removed`: `TURN_QUEUES` has no entry for the merchant after a call that returns, after one that raises, after `Busy` and after a cancel; while a call waits behind a holder, the entry counts 2.
- `test_req_s12_05_wait_does_not_block_the_loop`: while one call waits 0.5 s for a held turn, a probe task that repeats `asyncio.sleep(0.01)` completes at least 30 sleeps, and `time.sleep` replaced by a function that raises is never called. `test_req_s12_05_waiting_calls_hold_no_connection`: with `database_pool_size=2` and `close()` before and after, a holder and two waiting calls of one merchant, a call of another merchant gets its turn within 0.5 s.
- `test_req_s12_06_busy_after_wait_limit`: with `turn_wait_seconds=1` and a held turn, `Busy` comes after 0.9 to 1.5 s and the work is not called. `test_req_s12_06_free_turn_runs_at_first_attempt`: the counter-proof, under 0.2 s. `test_req_s12_06_first_attempt_runs_without_time_left`: with a clock that puts the first attempt after the deadline and an idle pool connection, the work runs once and no `Unavailable` is raised.
- `test_req_s12_07_turn_is_released_after_work`: after a call that returns and after one that raises, a new session gets `pg_try_advisory_lock` on the key.
- `test_req_s12_08_lost_connection_releases_turn`: during the work, the test terminates the backend of the turn; a new session then gets `pg_try_advisory_lock` on the key of the merchant before the first work ends; the first call still returns its result, and the log has `gate_release_failed`.
- `test_req_s12_09_cancel_while_waiting_leaves_no_lock`: a task cancelled behind a holder leaves no lock after the holder ended; without a holder, a task whose first attempt is followed by `asyncio.sleep(0.3)`, through a wrapper that replaces `run_in_threadpool` of `app.gate.admission`, is cancelled during that sleep, and a new session then gets the lock. `test_req_s12_09_cancel_while_working_keeps_turn`: cancelled during its work, the first task is not done 0.3 s later and a second call has not run; after the work ends, the first task ends as cancelled and the second work runs.
- `test_req_s12_10_wait_is_logged_only_after_a_retry`: `gate_wait` after a wait, and not for a free turn.
- `test_req_s12_11_close_then_new_pool_works`: `close()`, then `run_in_turn` runs; importing `app.gate` opens no connection.
- `test_req_s12_12_unreachable_database_is_unavailable`: with `database_url` on port 1 and `turn_wait_seconds=1`, after `close()`, `run_in_turn` raises `Unavailable` within 2 s and the work is not called; `close()` at the end.
- `test_req_s12_13_concurrent_calls_count_once_each`: 35 threads call `check_rate` once each with the limit 30; exactly 30 results are `0`. `test_req_s12_13_window_restarts`: with `RATE_WINDOW_SECONDS` set to 1 by `monkeypatch`, a call 1.1 s after the first returns `0` again.
- `test_req_s12_14_limit_returns_seconds_left`: with the limit 3, three calls return `0` and the fourth a number from 1 to 60; another merchant gets `0`.
- `test_req_s12_15_same_request_is_replayed`: after `remember`, `replay` with the same key and hash returns the response; an unknown key and a claimed key without a response return `None`.
- `test_req_s12_22_unfinished_key_never_runs_again`: a claimed row without a response aged 11 minutes and aged 23 hours makes `claim` raise `Unfinished` with the same hash, and `KeyConflict` with another hash; the row is unchanged after each call. Aged exactly 24 hours and aged 25 hours, without a call of `purge`, `claim` returns `None` and stores the new hash with `response` `NULL`. A row with a response aged 23 hours is replayed, and aged 25 hours it is missing.
- `test_req_s12_21_claim_then_repeat`: the first `claim` returns `None` and stores a row with `response` `NULL`; a second `claim` with the same hash raises `Unfinished`; after `remember`, `claim` returns the response; with another hash, `claim` raises `KeyConflict`; with the row aged 25 hours, `claim` returns `None` and the row has the new hash and `NULL`.
- `test_req_s12_16_other_body_raises_key_conflict`: the same key with another hash raises for `replay` and for `claim`; with the row's `created_at` set 25 hours back, the same call returns `None`.
- `test_req_s12_17_remember_fills_claimed_row`: after `claim`, `remember` fills the row, and `replay` returns the response; `remember` without an earlier `claim` inserts the row.
- `test_req_s12_18_reset_touches_one_merchant`: the rows of a second `unique_user_id` stay.
- `test_req_s12_19_purge_deletes_old_keys`: a row with a response aged 25 hours and a row without a response aged 25 hours are deleted and counted; a row with a response aged 11 minutes and a row without a response aged 11 minutes stay.
- `test_req_s12_20_database_error_is_unavailable`: `connection` of `app.gate.admission` replaced by a context manager that raises `psycopg.OperationalError("postgresql://secret")`; `check_rate`, `replay` and `claim` raise `Unavailable` whose message is `rate failed: OperationalError`, `replay failed: OperationalError` or `claim failed: OperationalError`.

## Acceptance

```bash
docker compose up -d --wait db
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run --env-file .env pytest -q tests/gate tests/test_repository_rules.py
```

## Out of scope

- The arrival order of the requests of one merchant across several server processes. Between processes the lock is retried, so a later request can take the turn before an earlier one.
- A sliding window, a limit by IP address and a limit for all merchants together. With the fixed window, a merchant can send up to twice the limit around the end of a window.
- A limit on the operator and erasure routes.
- A second run of a request whose key was claimed and that failed: its repeats get HTTP 409 for `IDEMPOTENCY_HOURS`, and the client sends the message again with a new key.
- A turn that survives the loss of its connection: when the turn connection is lost during the work, a second request of the merchant can run beside the first one.

## Measured facts

- PostgreSQL 17 and `psycopg` 3.3.10: `pg_try_advisory_lock` on a key held by another session returns false; `pg_advisory_unlock_all()` frees it; a terminated backend frees it at once, and a later statement on the lost connection raises `AdminShutdown` and leaves the connection closed.
- A bigint advisory key appears in `pg_locks` with `objsubid = 1`, `classid` the high 32 bits and `objid` the low 32 bits.
- `psycopg_pool` 3.3.4: `PoolTimeout` and `PoolClosed` are subclasses of `psycopg.OperationalError`. `getconn(timeout=0.3)` on a full pool raised after 0.31 s; on a closed port, `getconn(timeout=1)` raised `PoolTimeout` after 1.01 s. A closed connection given to `putconn` is discarded.
- The turn of this spec, with attempts through `run_in_threadpool` of Starlette 1.10.0: a held turn gave `Busy` after 1.02 s with a limit of 1 s; another merchant entered in 0.001 s; a probe task completed 44 sleeps of 10 ms in 0.5 s beside a waiting call; a context variable reached the work; enter and leave took 1.05 ms.
- A task cancelled during its work kept the turn: 0.5 s later the second call had not run; it ran after the first work ended.
- Four calls of one merchant, 10 ms apart, with work of 50 ms, ran in arrival order in 20 of 20 rounds with the `asyncio.Lock` queue, and in 9 of 10 rounds without it. No queue entry remained.
- With the queue, a held turn gave `Busy` after 1.00 s with a limit of 1 s, and enter and leave took 0.96 ms.
- The rate statement: 35 concurrent calls with separate connections returned the counts 1 to 35 once each. `now()` is the start of the transaction, so two calls in one transaction see the same time.
