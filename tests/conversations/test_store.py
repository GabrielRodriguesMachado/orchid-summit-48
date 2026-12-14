import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app import conversations
from app.common import connection
from app.conversations import store

OLD = datetime(1999, 1, 1, tzinfo=UTC)
BEFORE = datetime(2000, 1, 1, tzinfo=UTC)


@pytest.fixture
def user(unique_user_id, monkeypatch):
    monkeypatch.setattr(store, "get_settings", lambda: SimpleNamespace(conversation_idle_hours=24))
    yield unique_user_id
    conversations.delete_user(unique_user_id)
    conversations.delete_user(unique_user_id + "-other")


def age(cid, hours):
    with connection() as conn:
        conn.execute(
            """UPDATE conversations SET started_at = now() - interval '48 hours',
               last_activity_at = now() - make_interval(hours => %s) WHERE conversation_id = %s""",
            (hours, cid),
        )


def database_now():
    with connection() as conn:
        return conn.execute("SELECT now()").fetchone()[0]


def times(cid):
    with connection() as conn:
        return conn.execute(
            "SELECT started_at, last_activity_at FROM conversations WHERE conversation_id = %s", (cid,)
        ).fetchone()


def old_conversation(user, seconds=0):
    cid = str(uuid4())
    instant = OLD + timedelta(seconds=seconds)
    with connection() as conn:
        conn.execute("INSERT INTO conversations VALUES (%s, %s, %s, %s)", (cid, user, instant, instant))
    return cid


def ticket(cid, status, message_at=None):
    with connection() as conn:
        conn.execute(
            """INSERT INTO tickets (ticket_id, conversation_id, status, trigger, reason, route, agents, language)
               VALUES (%s, %s, %s, 'merchant_request', 'help', 'support', '{}', 'en')""",
            (cid, cid, status),
        )
        if message_at is not None:
            conn.execute(
                """INSERT INTO ticket_messages (ticket_id, author, body, created_at)
                   VALUES (%s, 'operator', 'answer', %s)""",
                (cid, message_at),
            )


def with_children(user):
    cid = old_conversation(user)
    ticket(cid, "closed", OLD)
    with connection() as conn:
        conn.execute(
            """INSERT INTO request_metrics
               (request_id, conversation_id, kind, latency_ms, input_tokens, output_tokens, steps)
               VALUES (gen_random_uuid(), %s, 'chat', 0, 0, 0, '[]')""",
            (cid,),
        )
    return cid


def counts(cid):
    with connection() as conn:
        return conn.execute(
            """SELECT (SELECT count(*) FROM conversations WHERE conversation_id = %s),
                      (SELECT count(*) FROM tickets WHERE ticket_id = %s),
                      (SELECT count(*) FROM ticket_messages WHERE ticket_id = %s),
                      (SELECT count(*) FROM request_metrics WHERE conversation_id = %s)""",
            (cid, cid, cid, cid),
        ).fetchone()


def test_req_s13_01_same_conversation_within_idle_limit(user):
    first = conversations.resolve(user)
    assert conversations.resolve(user) == first
    age(first, 23)
    assert conversations.resolve(user) == first
    age(first, 25)
    second = conversations.resolve(user)
    age(second, 22)
    age(first, 21)
    assert conversations.resolve(user) == first


@pytest.mark.parametrize(("limit", "hours"), [(24, 25), (2, 3)])
def test_req_s13_01_new_conversation_after_idle_limit(user, monkeypatch, limit, hours):
    monkeypatch.setattr(store, "get_settings", lambda: SimpleNamespace(conversation_idle_hours=limit))
    first = conversations.resolve(user)
    age(first, 1)
    assert conversations.resolve(user) == first
    age(first, hours)
    second = conversations.resolve(user)
    assert second != first
    assert conversations.conversation_ids(user) == [first, second]


def test_req_s13_02_pinned_conversation_ignores_age(user):
    first = conversations.resolve(user)
    age(first, 30)
    second = conversations.resolve(user)
    assert first != second
    other = old_conversation(user + "-other")
    snapshot = [times(cid) for cid in (first, second, other)]
    for pin in (other, str(uuid4())):
        with pytest.raises(ValueError):
            conversations.resolve(user, pinned_conversation_id=pin)
        assert [times(cid) for cid in (first, second, other)] == snapshot
        assert conversations.conversation_ids(user) == [first, second]
    assert conversations.resolve(user, pinned_conversation_id=first) == first
    assert times(first)[1] > snapshot[0][1]


def test_req_s13_03_resolve_updates_last_activity(user):
    start = database_now()
    cid = conversations.resolve(user)
    assert str(UUID(cid)) == cid
    created, active = times(cid)
    assert start <= created == active <= database_now()
    age(cid, 3)
    assert conversations.resolve(user) == cid
    assert start <= times(cid)[1] <= database_now()


def test_req_s13_04_merchants_do_not_share(user):
    assert conversations.resolve(user) != conversations.resolve(user + "-other")


def test_req_s13_05_log_has_new_conversation_flag(user, caplog):
    with caplog.at_level(logging.INFO):
        cid = conversations.resolve(user)
        conversations.resolve(user)
    assert [(r.conversation_id, r.new_conversation) for r in caplog.records if r.msg == "conversation_resolved"] == [
        (cid, True),
        (cid, False),
    ]


def test_req_s13_06_conversation_ids_oldest_first(user):
    last = old_conversation(user, 2)
    first = old_conversation(user)
    old_conversation(user + "-other")
    middle = old_conversation(user, 1)
    assert conversations.conversation_ids(user) == [first, middle, last]


def test_req_s13_07_delete_user_cascades(user):
    first = with_children(user)
    second = old_conversation(user)
    other = with_children(user + "-other")
    assert counts(first) == (1, 1, 1, 1)
    conversations.delete_user(user)
    assert counts(first) == (0, 0, 0, 0)
    assert times(second) is None
    assert counts(other) == (1, 1, 1, 1)


def test_req_s13_08_stale_skips_open_tickets_and_recent_activity(user):
    def candidates():
        return [pair for pair in conversations.stale(BEFORE) if pair[0] == user]

    recent = conversations.resolve(user)
    first, opened, closed, pending, old = [old_conversation(user, i) for i in (2, 1, 4, 3, 0)]
    ticket(opened, "open")
    ticket(closed, "closed")
    ticket(pending, "closed", datetime.now(UTC))
    ticket(old, "closed", OLD)
    assert candidates() == [(user, old), (user, first), (user, closed)]
    with connection() as conn:
        conn.execute("UPDATE ticket_messages SET delivered_at = now() WHERE ticket_id = %s", (pending,))
    assert candidates() == [(user, old), (user, first), (user, pending), (user, closed)]
    assert conversations.conversation_ids(user) == [old, opened, first, pending, closed, recent]


def test_req_s13_15_is_stale_rechecks_one_conversation(user):
    cid = old_conversation(user)
    assert conversations.is_stale(cid, BEFORE)
    ticket(cid, "closed", OLD)
    assert conversations.is_stale(cid, BEFORE)
    age(cid, 0)
    assert not conversations.is_stale(cid, BEFORE)
    opened = old_conversation(user)
    ticket(opened, "open")
    assert not conversations.is_stale(opened, BEFORE)
    for instant in (BEFORE, datetime.now(UTC)):
        pending = old_conversation(user)
        ticket(pending, "closed", instant)
        assert not conversations.is_stale(pending, BEFORE)
    assert not conversations.is_stale(str(uuid4()), BEFORE)


def test_req_s13_14_delete_removes_given_ids(user):
    first = with_children(user)
    second = with_children(user)
    assert counts(first) == (1, 1, 1, 1)
    conversations.delete([first, str(uuid4())])
    assert counts(first) == (0, 0, 0, 0)
    assert counts(second) == (1, 1, 1, 1)
