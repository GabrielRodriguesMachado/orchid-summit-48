from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, Mock, call
from uuid import UUID

import pytest

from app.api import admin
from app.common import Principal, RequestContext, ServiceEvent, Ticket, TicketBrief

NOW = datetime(2026, 1, 1, tzinfo=UTC)
BEFORE = NOW - timedelta(days=10)
TICKET = Ticket(
    "ticket",
    "owner",
    "pinned",
    "open",
    TicketBrief("merchant_request", "help", "support", [], "es"),
    NOW,
    None,
    None,
    None,
)


@pytest.fixture
def calls(monkeypatch):
    calls = Mock()
    for module, names in [
        (admin.conversations, "conversation_ids delete_user stale is_stale delete"),
        (admin.graph, "clear_history resume"),
        (admin.accounts, "delete_requests user_exists"),
        (admin.gate, "reset"),
        (admin.auth, "audit"),
        (admin.handoff, "overdue get_ticket is_expired expire"),
        (admin.personality, "fixed"),
    ]:
        for name in names.split():
            monkeypatch.setattr(module, name, getattr(calls, name))
    monkeypatch.setattr(admin.pii, "delete_user", calls.delete_pii)
    monkeypatch.setattr(admin.pii, "purge", calls.vault)
    monkeypatch.setattr(admin.auth, "purge", calls.audits)
    monkeypatch.setattr(admin.gate, "purge", calls.keys)
    monkeypatch.setattr(admin, "get_settings", lambda: SimpleNamespace(ticket_expiry_hours=12))
    monkeypatch.setattr(admin, "datetime", Mock(now=Mock(return_value=NOW)))
    calls.conversation_ids.return_value = ["a", "b"]
    calls.overdue.return_value = []
    calls.get_ticket.return_value = TICKET
    calls.is_expired.return_value = True
    calls.fixed.return_value = "notice"
    calls.stale.return_value = [("first", "a"), ("second", "b")]
    calls.is_stale.return_value = True
    calls.vault.return_value = 5
    calls.audits.return_value = 3
    calls.keys.return_value = 7
    calls.user_exists.return_value = True

    def turn(user, work, *args):
        calls.begin(user)
        try:
            return work(*args)
        finally:
            calls.end()

    calls.turn = AsyncMock(side_effect=turn)
    monkeypatch.setattr(admin.gate, "run_in_turn", calls.turn)
    return calls


def test_req_s13_09_erase_calls_in_order(calls):
    admin.erase("owner", "actor")
    steps = [
        call.conversation_ids("owner"),
        call.clear_history("a"),
        call.clear_history("b"),
        call.delete_user("owner"),
        call.delete_pii("owner"),
        call.delete_requests("owner"),
        call.reset("owner"),
        call.audit("actor", "admin", "merchant_erased", "owner"),
    ]
    assert calls.mock_calls == steps
    calls.reset_mock()
    calls.delete_pii.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        admin.erase("owner", "actor")
    assert calls.mock_calls == steps[:5]


def test_req_s13_10_purge_counts_and_order(calls, monkeypatch):
    calls.overdue.return_value = [TICKET]
    calls.candidate.side_effect = [True, False]
    monkeypatch.setattr(admin, "purge_conversation", calls.candidate)
    assert admin.purge(10) == {"conversations": 1, "vault_rows": 5, "audit_rows": 3, "idempotency_keys": 7}
    admin.datetime.now.assert_called_once_with(UTC)
    context = calls.resume.call_args.args[1]
    assert UUID(context.request_id).version == 4
    assert calls.mock_calls == [
        call.overdue(),
        call.turn("owner", ANY, "ticket"),
        call.begin("owner"),
        call.get_ticket("ticket"),
        call.is_expired(TICKET),
        call.fixed("ticket_expired", "", language="es", ticket_id="ticket", hours=12),
        call.resume(
            ServiceEvent("expiry", "ticket", notice="notice"), RequestContext("owner", context.request_id, "pinned")
        ),
        call.end(),
        call.stale(BEFORE),
        call.turn("first", calls.candidate, "a", BEFORE),
        call.begin("first"),
        call.candidate("a", BEFORE),
        call.end(),
        call.turn("second", calls.candidate, "b", BEFORE),
        call.begin("second"),
        call.candidate("b", BEFORE),
        call.end(),
        call.vault(BEFORE),
        call.audits(BEFORE),
        call.keys(),
    ]


@pytest.mark.parametrize("current", [None, replace(TICKET, status="closed"), TICKET])
def test_req_s13_10_rechecks_overdue_ticket(calls, current):
    calls.overdue.return_value = [TICKET]
    calls.get_ticket.return_value = current
    calls.is_expired.return_value = current != TICKET
    admin.purge(10)
    calls.get_ticket.assert_called_once_with("ticket")
    calls.resume.assert_not_called()
    calls.expire.assert_not_called()


def test_req_s13_10_busy_ticket_waits_for_next_run(calls):
    calls.overdue.return_value = [TICKET]
    calls.turn.side_effect = admin.gate.Busy
    admin.purge(10)
    calls.get_ticket.assert_not_called()
    calls.resume.assert_not_called()
    calls.stale.assert_called_once_with(BEFORE)
    calls.keys.assert_called_once_with()


def test_req_s13_16_each_conversation_in_its_turn(calls):
    calls.is_stale.side_effect = [False, True]
    assert admin.purge(10)["conversations"] == 1
    assert calls.mock_calls == [
        call.overdue(),
        call.stale(BEFORE),
        call.turn("first", admin.purge_conversation, "a", BEFORE),
        call.begin("first"),
        call.is_stale("a", BEFORE),
        call.end(),
        call.turn("second", admin.purge_conversation, "b", BEFORE),
        call.begin("second"),
        call.is_stale("b", BEFORE),
        call.clear_history("b"),
        call.delete(["b"]),
        call.end(),
        call.vault(BEFORE),
        call.audits(BEFORE),
        call.keys(),
    ]


def test_req_s13_16_busy_turn_leaves_conversation(calls):
    calls.begin.side_effect = [admin.gate.Busy, None]
    assert admin.purge(10)["conversations"] == 1
    calls.is_stale.assert_called_once_with("b", BEFORE)
    calls.clear_history.assert_called_once_with("b")
    calls.delete.assert_called_once_with(["b"])


def test_req_s13_16_history_error_stops_purge(calls):
    calls.clear_history.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        admin.purge(10)
    calls.clear_history.assert_called_once_with("a")
    calls.delete.assert_not_called()
    calls.vault.assert_not_called()
    calls.audits.assert_not_called()
    calls.keys.assert_not_called()


@pytest.fixture
def post(http, calls, monkeypatch):
    monkeypatch.setattr(admin, "erase", calls.erase)

    def request(role="admin"):
        http.verify_token.return_value = Principal("actor", role)
        return http.client.post("/admin/erasures", json={"user_id": "owner"})

    return request


def test_req_s13_11_admin_role_and_unknown_merchant(post, calls):
    for role in ("merchant", "operator"):
        assert post(role).status_code == 403
    calls.user_exists.assert_not_called()
    calls.user_exists.return_value = False
    response = post()
    assert response.status_code == 404
    assert response.json() == {"detail": "Unknown user_id"}
    calls.user_exists.assert_called_once_with("owner")
    calls.turn.assert_not_called()
    calls.erase.assert_not_called()


def test_req_s13_12_erasure_runs_in_turn(post, calls):
    response = post()
    assert response.status_code == 204
    assert response.content == b""
    assert calls.mock_calls == [
        call.user_exists("owner"),
        call.turn("owner", calls.erase, "owner", "actor"),
        call.begin("owner"),
        call.erase("owner", "actor"),
        call.end(),
    ]


@pytest.mark.parametrize(
    ("error", "detail", "retry"),
    [
        (admin.gate.Busy, "A previous message is still being processed", "5"),
        (admin.gate.Unavailable, "Service unavailable", None),
    ],
)
def test_req_s13_13_busy_or_unavailable_gate_gets_503(post, calls, error, detail, retry):
    calls.turn.side_effect = error
    response = post()
    assert response.status_code == 503
    assert response.json() == {"detail": detail}
    assert response.headers.get("Retry-After") == retry
    calls.erase.assert_not_called()
