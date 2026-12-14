from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.auth import audit, purge
from app.common import connection, request_scope


@pytest.fixture
def actor(unique_user_id):
    yield unique_user_id
    with connection() as conn:
        conn.execute("DELETE FROM audit_log WHERE actor = %s", (unique_user_id,))


def rows(actor):
    with connection() as conn:
        return conn.execute(
            "SELECT role, action, target, request_id FROM audit_log WHERE actor = %s ORDER BY target", (actor,)
        ).fetchall()


def test_req_s11_06_audit_row_has_request_id(actor):
    request_id = uuid4()
    with request_scope(str(request_id)):
        audit(actor, "operator", "ticket_read", "ticket")
    audit(actor, "analyst", "trace_read", "trace")
    assert rows(actor) == [
        ("operator", "ticket_read", "ticket", request_id),
        ("analyst", "trace_read", "trace", None),
    ]


def test_req_s11_06_audit_joins_caller_transaction(actor):
    with pytest.raises(RuntimeError, match="rollback"), connection() as conn:
        audit(actor, "merchant", "action_executed", "visit", conn=conn)
        raise RuntimeError("rollback")
    assert rows(actor) == []
    with connection() as conn:
        audit(actor, "merchant", "action_executed", "visit", conn=conn)
    assert rows(actor) == [("merchant", "action_executed", "visit", None)]


def test_req_s11_07_purge_deletes_only_old_rows(actor):
    before = datetime(2000, 1, 1, tzinfo=UTC)
    with connection() as conn:
        for target in ("old1", "old2", "boundary", "new"):
            audit(actor, "admin", "merchant_erased", target, conn=conn)
        conn.execute(
            "UPDATE audit_log SET created_at = %s WHERE actor = %s AND target IN ('old1', 'old2')",
            (datetime(1999, 1, 1, tzinfo=UTC), actor),
        )
        conn.execute("UPDATE audit_log SET created_at = %s WHERE actor = %s AND target = 'boundary'", (before, actor))
    assert purge(before) >= 2
    assert [row[2] for row in rows(actor)] == ["boundary", "new"]
