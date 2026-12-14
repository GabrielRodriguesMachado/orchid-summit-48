import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from datetime import timedelta
from threading import Barrier

import psycopg
import pytest

from app import gate
from app.common import connection
from app.gate import admission

ANSWER = {"answer": "ok"}


def age(user, interval, key="key"):
    with admission.connection() as conn:
        conn.execute(
            "UPDATE idempotency_keys SET created_at = now() - %s WHERE user_id = %s AND key = %s", (interval, user, key)
        )


def stored(user, key="key"):
    with admission.connection() as conn:
        return conn.execute(
            "SELECT body_hash,response,created_at FROM idempotency_keys WHERE user_id = %s AND key = %s", (user, key)
        ).fetchone()


def test_req_s12_13_concurrent_calls_count_once_each(user, configure):
    configure(rate_limit_per_minute=30)
    ready = Barrier(35)

    def check():
        ready.wait(timeout=5)
        return gate.check_rate(user)

    with ThreadPoolExecutor(max_workers=35) as pool:
        calls = [pool.submit(check) for _ in range(35)]
        assert [call.result() for call in calls].count(0) == 30
    with connection() as conn:
        assert conn.execute("SELECT requests FROM rate_limits WHERE user_id = %s", (user,)).fetchone() == (35,)


def test_req_s12_13_window_restarts(user, configure, monkeypatch):
    configure(rate_limit_per_minute=1)
    monkeypatch.setattr(admission, "RATE_WINDOW_SECONDS", 1)
    assert gate.check_rate(user) == 0
    assert gate.check_rate(user) == 1
    time.sleep(1.1)
    assert gate.check_rate(user) == 0


def test_req_s12_14_limit_returns_seconds_left(user, other, configure):
    configure(rate_limit_per_minute=3)
    assert [gate.check_rate(user) for _ in range(3)] == [0, 0, 0]
    assert 1 <= gate.check_rate(user) <= 60
    assert gate.check_rate(other) == 0


def test_req_s12_15_same_request_is_replayed(user, other):
    gate.remember(user, "key", "hash", ANSWER)
    assert gate.replay(user, "key", "hash") == ANSWER
    assert gate.replay(other, "key", "hash") is None
    assert gate.replay(user, "unknown", "hash") is None
    gate.claim(user, "pending", "hash")
    assert gate.replay(user, "pending", "hash") is None


@pytest.mark.parametrize(
    "interval", [timedelta(minutes=11), timedelta(hours=23), timedelta(hours=24), timedelta(hours=25)]
)
def test_req_s12_22_unfinished_key_never_runs_again(user, interval, monkeypatch):
    with connection() as conn:
        monkeypatch.setattr(admission, "connection", lambda: nullcontext(conn))
        gate.claim(user, "key", "hash")
        age(user, interval)
        original = stored(user)
        if interval < timedelta(hours=24):
            with pytest.raises(gate.Unfinished):
                gate.claim(user, "key", "hash")
            assert stored(user) == original
            with pytest.raises(gate.KeyConflict):
                gate.claim(user, "key", "new")
            assert stored(user) == original
        else:
            assert gate.claim(user, "key", "new") is None
            assert stored(user) == ("new", None, conn.execute("SELECT now()").fetchone()[0])
        gate.remember(user, "done", "hash", ANSWER)
        age(user, interval, "done")
        expected = ANSWER if interval < timedelta(hours=24) else None
        assert gate.replay(user, "done", "hash") == expected


def test_req_s12_21_claim_then_repeat(user):
    assert gate.claim(user, "key", "hash") is None
    assert stored(user)[:2] == ("hash", None)
    with pytest.raises(gate.Unfinished):
        gate.claim(user, "key", "hash")
    gate.remember(user, "key", "hash", ANSWER)
    assert gate.claim(user, "key", "hash") == ANSWER
    with pytest.raises(gate.KeyConflict):
        gate.claim(user, "key", "other")
    age(user, timedelta(hours=25))
    assert gate.claim(user, "key", "other") is None
    assert stored(user)[:2] == ("other", None)


def test_req_s12_16_other_body_raises_key_conflict(user):
    gate.remember(user, "key", "hash", ANSWER)
    for operation in (gate.replay, gate.claim):
        with pytest.raises(gate.KeyConflict):
            operation(user, "key", "new")
    age(user, timedelta(hours=25))
    assert gate.replay(user, "key", "new") is None
    assert gate.claim(user, "key", "new") is None


def test_req_s12_17_remember_fills_claimed_row(user):
    gate.claim(user, "key", "hash")
    age(user, timedelta(hours=23))
    created = stored(user)[2]
    gate.remember(user, "key", "hash", ANSWER)
    assert stored(user)[2] == created
    assert gate.replay(user, "key", "hash") == ANSWER
    gate.remember(user, "new", "hash", ANSWER)
    assert gate.replay(user, "new", "hash") == ANSWER
    age(user, timedelta(hours=25))
    gate.remember(user, "key", "other", {})
    assert gate.replay(user, "key", "other") == {}
    assert gate.claim(user, "key", "other") == {}


def test_req_s12_18_reset_touches_one_merchant(user, other, configure):
    configure(rate_limit_per_minute=1)
    for merchant in (user, other):
        gate.remember(merchant, "key", "hash", ANSWER)
        assert gate.check_rate(merchant) == 0
    gate.reset(user)
    assert stored(user) is None
    assert gate.check_rate(user) == 0
    assert stored(other)[:2] == ("hash", ANSWER)
    assert gate.check_rate(other) > 0


def test_req_s12_19_purge_deletes_old_keys(user, other, monkeypatch):
    with connection() as conn:
        conn.execute("CREATE TEMP TABLE idempotency_keys (LIKE public.idempotency_keys INCLUDING ALL) ON COMMIT DROP")
        monkeypatch.setattr(admission, "connection", lambda: nullcontext(conn))
        for key, interval in (("old", timedelta(hours=25)), ("young", timedelta(minutes=11))):
            gate.claim(user, key, "hash")
            gate.remember(other, key, "hash", ANSWER)
            for merchant in (user, other):
                age(merchant, interval, key)
        assert gate.purge() == 2
        assert stored(user, "old") is None
        assert stored(other, "old") is None
        assert stored(user, "young")[:2] == ("hash", None)
        assert stored(other, "young")[:2] == ("hash", ANSWER)


def test_req_s12_20_database_error_is_unavailable(user, monkeypatch):
    @contextmanager
    def broken():
        raise psycopg.OperationalError("postgresql://secret")
        yield

    with monkeypatch.context() as patch:
        patch.setattr(admission, "connection", broken)
        with pytest.raises(gate.Unavailable, match="^rate failed: OperationalError$"):
            gate.check_rate(user)
        for operation in (gate.replay, gate.claim):
            with pytest.raises(gate.Unavailable, match=f"^{operation.__name__} failed: OperationalError$"):
                operation(user, "key", "hash")
