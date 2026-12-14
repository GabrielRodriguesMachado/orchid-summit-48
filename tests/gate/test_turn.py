import asyncio
import logging
import subprocess
import sys
import time
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from threading import Event, get_ident
from unittest.mock import Mock

import psycopg
import pytest

from app import gate
from app.common import connection, get_settings
from app.gate import admission

pytestmark = pytest.mark.anyio


@contextmanager
def external_turn(user):
    with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
        assert conn.execute("SELECT pg_try_advisory_lock(hashtextextended('turn:' || %s, 0))", (user,)).fetchone() == (
            True,
        )
        yield


@asynccontextmanager
async def holder(user):
    started, finish = Event(), Event()

    def work():
        started.set()
        assert finish.wait(5)
        return 42

    task = asyncio.create_task(gate.run_in_turn(user, work))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        yield task
    finally:
        finish.set()
        await asyncio.wait({task})
    task.result()


def fail():
    raise ValueError


async def test_req_s12_01_work_runs_in_a_thread_with_context(user):
    value = ContextVar("value")
    value.set("caller")
    worker, context, result = await gate.run_in_turn(user, lambda x: (get_ident(), value.get(), x), 42)
    assert worker != get_ident()
    assert (context, result) == ("caller", 42)


async def test_req_s12_01_work_exception_is_raised(user):
    error = ValueError()
    with pytest.raises(ValueError) as raised:
        await gate.run_in_turn(user, Mock(side_effect=error))
    assert raised.value is error
    with external_turn(user):
        pass


async def test_req_s12_02_second_call_waits_for_the_first(user):
    started = Event()
    async with holder(user):
        second = asyncio.create_task(gate.run_in_turn(user, started.set))
        await asyncio.sleep(0.5)
        assert not started.is_set()
    await second
    assert started.is_set()


async def test_req_s12_02_other_merchant_does_not_wait(user, other):
    async with holder(user):
        assert await asyncio.wait_for(gate.run_in_turn(other, int, 3), 0.2) == 3


async def test_req_s12_03_calls_run_in_arrival_order(user):
    order = []

    def work(index):
        time.sleep(0.05)
        order.append(index)

    for _ in range(20):
        order.clear()
        calls = []
        for i in range(4):
            calls.append(asyncio.create_task(gate.run_in_turn(user, work, i)))
            await asyncio.sleep(0.01)
        await asyncio.gather(*calls)
        assert order == [0, 1, 2, 3]


async def test_req_s12_04_queue_entry_is_removed(user, configure):
    configure(turn_wait_seconds=1)
    async with holder(user):
        waiter = asyncio.create_task(gate.run_in_turn(user, int))
        await asyncio.sleep(0)
        assert admission.TURN_QUEUES[user][1] == 2
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert admission.TURN_QUEUES[user][1] == 1
        with pytest.raises(gate.Busy):
            await gate.run_in_turn(user, fail)
        assert admission.TURN_QUEUES[user][1] == 1
    assert user not in admission.TURN_QUEUES
    with pytest.raises(ValueError):
        await gate.run_in_turn(user, fail)
    assert user not in admission.TURN_QUEUES
    with external_turn(user), pytest.raises(gate.Busy):
        await gate.run_in_turn(user, fail)
    assert user not in admission.TURN_QUEUES


async def test_req_s12_05_wait_does_not_block_the_loop(user, monkeypatch):
    async def probe():
        count = 0
        end = time.monotonic() + 0.5
        while time.monotonic() < end:
            await asyncio.sleep(0.01)
            count += 1
        return count

    with external_turn(user):
        monkeypatch.setattr(time, "sleep", Mock(side_effect=AssertionError))
        waiter = asyncio.create_task(gate.run_in_turn(user, int))
        assert await asyncio.create_task(probe()) >= 30
        assert not waiter.done()
        time.sleep.assert_not_called()
    await waiter


@pytest.fixture
def fresh_pool():
    gate.close()
    yield
    gate.close()


@pytest.mark.usefixtures("fresh_pool")
async def test_req_s12_05_waiting_calls_hold_no_connection(user, other, configure):
    configure(database_pool_size=2)
    async with holder(user):
        waiters = [asyncio.create_task(gate.run_in_turn(user, int)) for _ in range(2)]
        await asyncio.sleep(0)
        assert admission.TURN_QUEUES[user][1] == 3
        assert await asyncio.wait_for(gate.run_in_turn(other, int), 0.5) == 0
    await asyncio.gather(*waiters)


@pytest.mark.usefixtures("fresh_pool")
async def test_req_s12_05_retry_returns_the_only_connection(user, other, configure, monkeypatch):
    configure(database_pool_size=1, turn_wait_seconds=2)
    waiting = asyncio.Event()
    sleep = asyncio.sleep

    async def signal_retry(delay):
        if asyncio.current_task() is waiter:
            waiting.set()
        await sleep(delay)

    monkeypatch.setattr(admission, "TURN_RETRY_SECONDS", 1)
    monkeypatch.setattr(asyncio, "sleep", signal_retry)
    with external_turn(user):
        waiter = asyncio.create_task(gate.run_in_turn(user, int))
        await asyncio.wait_for(waiting.wait(), 1)
        assert await asyncio.wait_for(gate.run_in_turn(other, int), 0.5) == 0
        assert not waiter.done()
    await waiter


async def test_req_s12_06_busy_after_wait_limit(user, configure):
    configure(turn_wait_seconds=1)
    with external_turn(user):
        start = time.monotonic()
        with pytest.raises(gate.Busy):
            await gate.run_in_turn(user, fail)
        assert 0.9 <= time.monotonic() - start <= 1.5


async def test_req_s12_06_free_turn_runs_at_first_attempt(user, configure):
    configure(turn_wait_seconds=1)
    assert await asyncio.wait_for(gate.run_in_turn(user, int), 0.2) == 0


async def test_req_s12_06_first_attempt_runs_without_time_left(user, configure, monkeypatch):
    configure(turn_wait_seconds=1)
    await gate.run_in_turn(user, int)
    clock = iter([0, 0])
    monkeypatch.setattr(admission, "monotonic", lambda: next(clock, 2))
    work = Mock()
    await gate.run_in_turn(user, work)
    work.assert_called_once_with()


async def test_req_s12_07_turn_is_released_after_work(user):
    await gate.run_in_turn(user, int)
    with external_turn(user):
        pass
    with pytest.raises(ValueError):
        await gate.run_in_turn(user, fail)
    with external_turn(user):
        pass


async def test_req_s12_08_lost_connection_releases_turn(user, turn_pid, caplog):
    async with holder(user) as task:
        with connection() as conn:
            assert conn.execute("SELECT pg_terminate_backend(%s, 1000)", (turn_pid(),)).fetchone() == (True,)
        with external_turn(user):
            assert not task.done()
    assert task.result() == 42
    (record,) = [r for r in caplog.records if r.message == "gate_release_failed"]
    assert record.user_id == user and record.error_type and record.levelno == logging.WARNING


async def test_req_s12_09_cancel_while_waiting_leaves_no_lock(user, monkeypatch):
    async with holder(user):
        task = asyncio.create_task(gate.run_in_turn(user, fail))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    with external_turn(user):
        pass

    acquired = asyncio.Event()
    run = admission.run_in_threadpool

    async def delayed(func, *args):
        result = await run(func, *args)
        if not acquired.is_set():
            acquired.set()
            await asyncio.sleep(0.3)
        return result

    monkeypatch.setattr(admission, "run_in_threadpool", delayed)
    work = Mock()
    task = asyncio.create_task(gate.run_in_turn(user, work))
    await asyncio.wait_for(acquired.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    work.assert_not_called()
    assert user not in admission.TURN_QUEUES
    with external_turn(user):
        pass


async def test_req_s12_09_cancel_while_working_keeps_turn(user, turn_pid):
    started = Event()
    with pytest.raises(asyncio.CancelledError):
        async with holder(user) as first:
            pid = turn_pid()
            first.cancel()
            second = asyncio.create_task(gate.run_in_turn(user, started.set))
            await asyncio.sleep(0.3)
            assert not first.done() and not started.is_set()
            assert turn_pid() == pid
    assert first.cancelled()
    await second
    assert started.is_set()
    assert user not in admission.TURN_QUEUES


async def test_req_s12_10_wait_is_logged_only_after_a_retry(user, caplog):
    caplog.set_level(logging.INFO)
    await gate.run_in_turn(user, int)
    assert "gate_wait" not in caplog.messages
    with external_turn(user):
        task = asyncio.create_task(gate.run_in_turn(user, int))
        await asyncio.sleep(0.3)
    await task
    (record,) = [r for r in caplog.records if r.message == "gate_wait"]
    assert record.user_id == user and record.waited_ms >= 300


async def test_req_s12_11_close_then_new_pool_works(user):
    subprocess.run([sys.executable, "-c", "from app.gate import admission; assert admission._pool is None"], check=True)
    await gate.run_in_turn(user, int)
    pool = admission._pool
    gate.close()
    assert pool.closed
    assert await gate.run_in_turn(user, int, 4) == 4


@pytest.mark.usefixtures("fresh_pool")
async def test_req_s12_12_unreachable_database_is_unavailable(user, configure):
    configure(database_url="postgresql://localhost:1/test", turn_wait_seconds=1)
    start = time.monotonic()
    with pytest.raises(gate.Unavailable, match="^turn failed: PoolTimeout$"):
        await gate.run_in_turn(user, fail)
    assert time.monotonic() - start < 2
