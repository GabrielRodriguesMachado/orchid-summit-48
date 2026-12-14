from dataclasses import replace

import pytest

from app import gate
from app.common import connection, get_settings
from app.gate import admission


@pytest.fixture
def user(unique_user_id):
    yield unique_user_id
    gate.reset(unique_user_id)


@pytest.fixture
def other(user):
    second = user + "-other"
    yield second
    gate.reset(second)


@pytest.fixture
def configure(monkeypatch):
    def apply(**changes):
        settings = replace(get_settings(), **changes)
        monkeypatch.setattr(admission, "get_settings", lambda: settings)

    return apply


@pytest.fixture
def turn_pid(user):
    def find():
        with connection() as conn:
            row = conn.execute(
                """
                SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND objsubid = 1
                AND ((classid::bigint << 32) | objid::bigint) = hashtextextended('turn:' || %s, 0)
                """,
                (user,),
            ).fetchone()
            assert row
            return row[0]

    return find
