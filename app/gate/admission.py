import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from threading import Lock
from time import monotonic

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from starlette.concurrency import run_in_threadpool

from app.common import connection, get_logger, get_settings

TURN_RETRY_SECONDS = 0.2
TURN_QUEUES: dict[str, tuple[asyncio.Lock, int]] = {}
RATE_WINDOW_SECONDS = 60
IDEMPOTENCY_HOURS = 24

_logger = get_logger(__name__)
_pool: ConnectionPool | None = None
_pool_lock = Lock()


class Busy(Exception): ...


class Unavailable(Exception): ...


class KeyConflict(Exception): ...


class Unfinished(Exception): ...


def _turn_pool() -> ConnectionPool:
    global _pool
    with _pool_lock:
        if _pool is None:
            settings = get_settings()
            _pool = ConnectionPool(
                settings.database_url,
                min_size=0,
                max_size=settings.database_pool_size,
                kwargs={"autocommit": True},
                open=True,
            )
        return _pool


def close() -> None:
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None


@contextmanager
def _translate_errors(operation: str) -> Iterator[None]:
    try:
        yield
    except psycopg.Error as exc:
        raise Unavailable(f"{operation} failed: {type(exc).__name__}") from None


class _Turn:
    def __init__(self, user_id: str):
        self.user_id = user_id
        self.conn: psycopg.Connection | None = None

    def attempt(self, deadline: float) -> bool:
        with _translate_errors("turn"):
            self.pool = _turn_pool()
            conn = self.pool.getconn(timeout=max(0.001, deadline - monotonic()))
            try:
                row = conn.execute(
                    "SELECT pg_try_advisory_lock(hashtextextended('turn:' || %s, 0))", (self.user_id,)
                ).fetchone()
                if row and row[0]:
                    self.conn = conn
                    return True
            except psycopg.Error:
                conn.close()
                raise
            finally:
                if self.conn is None:
                    self.pool.putconn(conn)
        return False

    def release(self) -> None:
        assert self.conn is not None
        try:
            self.conn.execute("SELECT pg_advisory_unlock_all()")
        except psycopg.Error as exc:
            _logger.warning("gate_release_failed", extra={"user_id": self.user_id, "error_type": type(exc).__name__})
            self.conn.close()
        finally:
            self.pool.putconn(self.conn)


async def _run_to_completion[T](func: Callable[..., T], *args: object) -> T:
    """Defer cancellation until the worker has stopped using the turn."""
    task = asyncio.create_task(run_in_threadpool(func, *args))
    cancelled = False
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        if not task.cancelled():
            task.exception()
        raise asyncio.CancelledError
    return task.result()


async def _run_locked[T](user_id: str, start: float, deadline: float, work: Callable[..., T], *args: object) -> T:
    turn = _Turn(user_id)
    retried = False
    try:
        while not await _run_to_completion(turn.attempt, deadline):
            left = deadline - monotonic()
            if left <= 0:
                raise Busy
            await asyncio.sleep(min(TURN_RETRY_SECONDS, left))
            if monotonic() >= deadline:
                raise Busy
            retried = True
        if retried:
            _logger.info("gate_wait", extra={"user_id": user_id, "waited_ms": round((monotonic() - start) * 1000)})
        return await _run_to_completion(work, *args)
    finally:
        if turn.conn is not None:
            await _run_to_completion(turn.release)


async def run_in_turn[T](user_id: str, work: Callable[..., T], *args: object) -> T:
    start = monotonic()
    deadline = start + get_settings().turn_wait_seconds
    lock, count = TURN_QUEUES.get(user_id, (asyncio.Lock(), 0))
    TURN_QUEUES[user_id] = lock, count + 1
    try:
        try:
            await asyncio.wait_for(lock.acquire(), timeout=deadline - monotonic())
        except TimeoutError:
            raise Busy from None
        try:
            return await _run_locked(user_id, start, deadline, work, *args)
        finally:
            lock.release()
    finally:
        _, count = TURN_QUEUES[user_id]
        if count == 1:
            del TURN_QUEUES[user_id]
        else:
            TURN_QUEUES[user_id] = lock, count - 1


def check_rate(user_id: str) -> int:
    window = timedelta(seconds=RATE_WINDOW_SECONDS)
    with _translate_errors("rate"), connection() as conn:
        row = conn.execute(
            """
            INSERT INTO rate_limits (user_id, window_start, requests) VALUES (%s, now(), 1)
            ON CONFLICT (user_id) DO UPDATE SET
                requests = CASE WHEN rate_limits.window_start <= now() - %s THEN 1 ELSE rate_limits.requests + 1 END,
                window_start = CASE WHEN rate_limits.window_start <= now() - %s THEN now() ELSE rate_limits.window_start END
            RETURNING requests, ceil(extract(epoch FROM window_start + %s - now()))::int
            """,
            (user_id, window, window, window),
        ).fetchone()
        assert row is not None
        return 0 if row[0] <= get_settings().rate_limit_per_minute else max(1, row[1])


def _live_key(
    conn: psycopg.Connection, user_id: str, key: str, body_hash: str
) -> tuple[str, dict[str, object] | None] | None:
    row = conn.execute(
        """
        SELECT body_hash, response FROM idempotency_keys
        WHERE user_id = %s AND key = %s AND created_at > now() - %s
        """,
        (user_id, key, timedelta(hours=IDEMPOTENCY_HOURS)),
    ).fetchone()
    if row and row[0] != body_hash:
        raise KeyConflict
    return row


def replay(user_id: str, key: str, body_hash: str) -> dict[str, object] | None:
    with _translate_errors("replay"), connection() as conn:
        row = _live_key(conn, user_id, key, body_hash)
        return row[1] if row else None


def claim(user_id: str, key: str, body_hash: str) -> dict[str, object] | None:
    with _translate_errors("claim"), connection() as conn:
        row = _live_key(conn, user_id, key, body_hash)
        if row:
            if row[1] is None:
                raise Unfinished
            return row[1]
        conn.execute(
            """
            INSERT INTO idempotency_keys (user_id, key, body_hash) VALUES (%s, %s, %s)
            ON CONFLICT (user_id, key) DO UPDATE SET body_hash = excluded.body_hash, response = NULL, created_at = now()
            """,
            (user_id, key, body_hash),
        )
        return None


def remember(user_id: str, key: str, body_hash: str, response: dict[str, object]) -> None:
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO idempotency_keys (user_id, key, body_hash, response) VALUES (%s, %s, %s, %s)
            ON CONFLICT (user_id, key) DO UPDATE SET body_hash = excluded.body_hash, response = excluded.response,
                created_at = CASE WHEN idempotency_keys.created_at <= now() - %s THEN now() ELSE idempotency_keys.created_at END
            """,
            (user_id, key, body_hash, Jsonb(response), timedelta(hours=IDEMPOTENCY_HOURS)),
        )


def reset(user_id: str) -> None:
    with connection() as conn:
        conn.execute("DELETE FROM rate_limits WHERE user_id = %s", (user_id,))
        conn.execute("DELETE FROM idempotency_keys WHERE user_id = %s", (user_id,))


def purge() -> int:
    with connection() as conn:
        return conn.execute(
            "DELETE FROM idempotency_keys WHERE created_at <= now() - %s", (timedelta(hours=IDEMPOTENCY_HOURS),)
        ).rowcount
