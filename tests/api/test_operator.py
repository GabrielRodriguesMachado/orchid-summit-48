from dataclasses import replace
from datetime import UTC, datetime
from time import sleep
from unittest.mock import ANY, AsyncMock, MagicMock, Mock, call

import pytest

from app.api import operator as api
from app.common import Principal, RequestContext, ServiceEvent, Ticket, TicketBrief, TicketMessage, get_settings

BASE = "/operator/tickets"
DETAIL = BASE + "/id"
MESSAGE = DETAIL + "/messages"
CLOSE = DETAIL + "/close"
NOW = datetime(2026, 12, 10, tzinfo=UTC)
T = Ticket(
    "id",
    "owner",
    "conversation",
    "open",
    TicketBrief("merchant_request", "[reason]", "support", ["support"], "es"),
    NOW,
    None,
    None,
    None,
    "[brief]",
)
CLOSED = replace(T, status="closed", summary="[summary]", closed_by="op", closed_at=NOW)
EXPIRY = ServiceEvent("expiry", "id", notice="ticket_expired")
POSTS = [(MESSAGE, "text", 201), (CLOSE, "note", 200)]


@pytest.fixture
def ops(http, monkeypatch):
    f = Mock()
    f.client = http.client
    f.verify = http.verify_token
    f.verify.return_value = Principal("op", "operator")
    for module, names in [
        (api.handoff, "get_ticket list_tickets overdue messages is_expired expire"),
        (api.pii, "mask restore"),
        (api.graph, "resume transcript"),
        (api.auth, "audit"),
        (api.metrics, "collect save"),
        (api.personality, "fixed"),
    ]:
        for name in names.split():
            monkeypatch.setattr(module, name, getattr(f, name))
    f.overdue.return_value = [T]
    f.get_ticket.return_value = T
    f.list_tickets.return_value = [T]
    f.is_expired.return_value = False
    f.messages.return_value = [TicketMessage(1, "id", "operator", "[body]", NOW, "op")]
    f.transcript.return_value = [{"role": "merchant", "text": "[history]"}]
    f.restore.side_effect = lambda text, user: text.strip("[]")
    f.mask.side_effect = lambda text, user, *, secrets: "masked"
    f.fixed.side_effect = lambda kind, sample, **kwargs: kind
    f.collect.return_value = MagicMock()
    f.collect.return_value.__enter__.return_value = "usage"

    def turn(user, work, *args):
        f.enter(user)
        result = work(*args)
        f.exit()
        return result

    f.turn = AsyncMock(name="run_in_turn", side_effect=turn)
    monkeypatch.setattr(api.gate, "run_in_turn", f.turn)
    return f


def context(response):
    return RequestContext("owner", response.headers["X-Request-Id"], "conversation")


def test_req_s16_15_routes_need_operator(ops):
    for role in ("merchant", "analyst", "admin", "operator"):
        ops.verify.return_value = Principal("actor", role)
        ops.get_ticket.return_value = None
        responses = [
            ops.client.get(DETAIL),
            ops.client.post(MESSAGE, json={"text": "abc"}),
            ops.client.post(CLOSE, json={"note": "abc"}),
        ]
        if role == "operator":
            assert all(r.status_code == 404 and r.json() == {"detail": "Unknown ticket"} for r in responses)
        else:
            responses.append(ops.client.get(BASE))
            assert all(r.status_code == 403 for r in responses)
    ops.turn.assert_not_called()


def test_req_s16_16_list_expires_then_returns_masked(ops):
    ops.is_expired.return_value = True
    ops.list_tickets.return_value = [CLOSED]
    response = ops.client.get(BASE + "?status=closed")
    assert response.status_code == 200
    ops.assert_has_calls(
        [
            call.overdue(),
            call.enter("owner"),
            call.get_ticket("id"),
            call.is_expired(T),
            call.fixed("ticket_expired", "", language="es", ticket_id="id", hours=get_settings().ticket_expiry_hours),
            call.resume(EXPIRY, context(response)),
            call.exit(),
            call.list_tickets("closed"),
        ]
    )
    assert response.json() == {
        "tickets": [
            dict(
                ticket_id="id",
                user_id="owner",
                status="closed",
                trigger="merchant_request",
                reason="[reason]",
                route="support",
                agents=["support"],
                language="es",
                opened_at=NOW.isoformat(),
                closed_at=NOW.isoformat(),
                closed_by="op",
                summary="[summary]",
                briefing="[brief]",
            )
        ]
    }
    ops.restore.assert_not_called()
    ops.audit.assert_not_called()
    ops.expire.assert_not_called()


@pytest.mark.parametrize("case", ["busy", "closed", "fresh"])
def test_req_s16_16_list_skips_a_ticket_that_cannot_expire_now(ops, case):
    if case == "busy":
        ops.turn.side_effect = api.gate.Busy
    elif case == "closed":
        ops.get_ticket.return_value = CLOSED
        ops.is_expired.return_value = True
    response = ops.client.get(BASE)
    assert response.status_code == 200 and response.json()["tickets"][0]["ticket_id"] == "id"
    ops.turn.assert_awaited_once()
    ops.resume.assert_not_called()


def check_detail(ops, response):
    assert response.status_code == 200
    body = response.json()
    assert (body["reason"], body["summary"], body["briefing"]) == ("reason", "summary", "brief")
    assert body["messages"] == [dict(author="operator", operator_id="op", text="body", created_at=NOW.isoformat())]
    assert body["transcript"] == [dict(role="merchant", text="history")]
    ops.transcript.assert_called_once_with("conversation")
    ops.audit.assert_called_once_with("op", "operator", "ticket_read", "id")
    assert all(c.args[1] == "owner" for c in ops.restore.call_args_list)


def test_req_s16_17_detail_restores_and_audits(ops):
    ops.get_ticket.return_value = CLOSED
    check_detail(ops, ops.client.get(DETAIL))
    ops.restore.reset_mock()
    ops.get_ticket.return_value = replace(T, briefing=None)
    assert ops.client.get(DETAIL).json()["briefing"] is None
    assert call(None, "owner") not in ops.restore.call_args_list


def test_req_s16_18_operator_message_is_masked(ops):
    response = ops.client.post(MESSAGE, json={"text": "reply"})
    assert response.status_code == 201 and response.json() == {"ticket_id": "id", "status": "open"}
    ops.assert_has_calls(
        [
            call.get_ticket("id"),
            call.enter("owner"),
            call.get_ticket("id"),
            call.is_expired(T),
            call.mask("reply", "owner", secrets=False),
            call.resume(ServiceEvent("operator_message", "id", "masked", "op"), context(response)),
            call.exit(),
        ]
    )
    ops.resume.reset_mock()
    expired(ops, MESSAGE, "text")


def test_req_s16_19_close_steps_in_order(ops):
    turn = ops.turn.side_effect

    def wait(*args):
        sleep(0.3)
        return turn(*args)

    ops.turn.side_effect = wait
    ops.get_ticket.side_effect = [T, T, CLOSED]
    response = ops.client.post(CLOSE, json={"note": "outcome"})
    check_detail(ops, response)
    ctx = context(response)
    ops.assert_has_calls(
        [
            call.get_ticket("id"),
            call.enter("owner"),
            call.get_ticket("id"),
            call.is_expired(T),
            call.mask("outcome", "owner", secrets=False),
            call.fixed("handoff_closed", "", language="es", ticket_id="id"),
            call.collect("handoff_summary"),
            call.collect().__enter__(),
            call.resume(ServiceEvent("operator_close", "id", "masked", "op", "handoff_closed"), ctx),
            call.collect().__exit__(None, None, None),
            call.get_ticket("id"),
            call.save(ctx.request_id, "conversation", "handoff_summary", "usage", ANY),
        ]
    )
    assert ops.save.call_args.args[-1] >= 300
    assert ops.mock_calls[-1] == call.exit()


@pytest.mark.parametrize("path,key,status", POSTS)
def test_req_s16_27_operator_text_keeps_public_codes(ops, path, key, status):
    text = "Para estorno, a senha é 0000 por padrão."
    assert ops.client.post(path, json={key: text}).status_code == status
    ops.mask.assert_called_once_with(text, "owner", secrets=False)


def test_req_s16_20_metrics_failure_keeps_response(ops, caplog):
    ops.save.side_effect = RuntimeError()
    ops.get_ticket.side_effect = [T, T, CLOSED]
    check_detail(ops, ops.client.post(CLOSE, json={"note": "result"}))
    assert any(
        r.levelname == "WARNING" and r.message == "metrics_save_failed" and r.error_type == "RuntimeError"
        for r in caplog.records
    )


@pytest.mark.parametrize("path,key,status", POSTS)
def test_req_s16_21_limits_and_errors(ops, path, key, status):
    for size in (0, 4001):
        assert ops.client.post(path, json={key: "a" * size}).status_code == 422
    ops.turn.assert_not_called()
    ops.get_ticket.assert_not_called()
    assert ops.client.post(path, json={key: "a" * 4000}).status_code == status
    ops.resume.side_effect = ValueError()
    response = ops.client.post(path, json={key: "a"})
    assert response.status_code == 409 and response.json() == {"detail": "Ticket is not open"}
    ops.turn.side_effect = api.gate.Busy
    response = ops.client.post(path, json={key: "a"})
    assert response.status_code == 503 and response.headers["Retry-After"] == "5"
    assert response.json() == {"detail": "A previous message is still being processed"}
    ops.turn.side_effect = api.gate.Unavailable
    for response in (ops.client.post(path, json={key: "a"}), ops.client.get(BASE)):
        assert response.status_code == 503 and response.json() == {"detail": "Service unavailable"}


@pytest.mark.parametrize(
    "path,key,event",
    [
        (MESSAGE, "text", ServiceEvent("operator_message", "id", "masked", "op")),
        (CLOSE, "note", ServiceEvent("operator_close", "id", "masked", "op", "handoff_closed")),
    ],
)
def test_req_s16_21_closed_ticket_reaches_resume(ops, path, key, event):
    ops.get_ticket.side_effect = [T, CLOSED]
    ops.resume.side_effect = ValueError()
    response = ops.client.post(path, json={key: "reply"})
    ops.resume.assert_called_once_with(event, context(response))
    assert response.status_code == 409 and response.json() == {"detail": "Ticket is not open"}


def expired(ops, path, key):
    ops.is_expired.return_value = True
    response = ops.client.post(path, json={key: "abc"})
    assert response.status_code == 409 and response.json() == {"detail": "Ticket is not open"}
    ops.resume.assert_called_once_with(EXPIRY, context(response))
    ops.collect.assert_not_called()


def test_req_s16_21_expired_close_only_expires(ops):
    expired(ops, CLOSE, "note")
