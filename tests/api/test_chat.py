import logging
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from app.api import chat
from app.common import (
    ChatRequest,
    GraphResult,
    RequestContext,
    ServiceEvent,
    Ticket,
    TicketBrief,
    TicketMessage,
    current_request_id,
)
from app.main import app

USER = "merchant"
PROTOCOL = "GN-20261213-AA11BB22"
NOW = datetime.now(UTC)
TICKET = Ticket(
    PROTOCOL,
    USER,
    "pinned",
    "open",
    TicketBrief("merchant_request", "reason", "support", [], "es"),
    NOW,
    None,
    None,
    None,
)
MESSAGES = [
    TicketMessage(i, PROTOCOL, "operator", text, NOW, "operator") for i, text in enumerate(["first", "second"], 1)
]
KEY = (USER, "key", sha256(ChatRequest(user_id=USER, message="original").model_dump_json().encode()).hexdigest())


def post(api, message="original", key=None, user=USER):
    return api.client.post(
        "/chat", json={"user_id": user, "message": message}, headers={"Idempotency-Key": key} if key is not None else {}
    )


@pytest.fixture
def api(http, monkeypatch):
    calls = Mock()
    calls.client = http.client
    for module, names in [
        (chat.accounts, "user_exists"),
        (chat.gate, "check_rate replay claim remember"),
        (chat.graph, "run resume"),
        (chat.pii, "mask restore"),
        (chat.handoff, "active_ticket is_expired pending mark_delivered"),
        (chat.metrics, "add_event save"),
        (chat.routing, "leave_handoff"),
        (chat.conversations, "resolve"),
        (chat.personality, "fixed"),
        (chat.actions, "cancel"),
    ]:
        for name in names.split():
            monkeypatch.setattr(module, name, getattr(calls, name))
    monkeypatch.setattr(chat.actions, "pending", calls.proposal)
    monkeypatch.setattr(chat, "get_settings", lambda: SimpleNamespace(ticket_expiry_hours=12))
    calls.proposal.return_value = None
    calls.user_exists.return_value = True
    calls.check_rate.return_value = 0
    calls.replay.return_value = calls.claim.return_value = calls.active_ticket.return_value = None
    calls.is_expired.return_value = calls.leave_handoff.return_value = False
    calls.pending.return_value = []
    calls.run.return_value = GraphResult("answer", ["support"], ["url"], None)
    calls.mask.return_value = "masked"
    calls.restore.side_effect = lambda text, user: text.replace("answer", "restored")
    calls.resolve.return_value = "conversation"
    calls.fixed.return_value = "notice"
    calls.usage = object()

    @contextmanager
    def collect(step):
        calls.enter(step)
        yield calls.usage
        calls.exit()

    monkeypatch.setattr(chat.metrics, "collect", collect)

    def turn(user, work, *args):
        calls.begin(user)
        try:
            return work(*args)
        finally:
            calls.end()

    calls.turn = AsyncMock(side_effect=turn)
    monkeypatch.setattr(chat.gate, "run_in_turn", calls.turn)
    return calls


def order(api, *names):
    actual = [item[0] for item in api.mock_calls if item[0] in names]
    assert actual == list(names)


def test_req_s00_23_token_of_another_merchant_gets_403(api):
    result = post(api, user="other")
    assert result.status_code == 403 and result.json() == {"detail": "Token does not match user_id"}
    api.user_exists.assert_not_called()


def test_req_s00_24_blank_or_long_message_gets_422(api):
    for message in (" \n ", "x" * 4001):
        assert post(api, message).status_code == 422
    api.user_exists.assert_not_called()
    api.mask.side_effect = lambda text, user: text
    assert post(api, " " + "x" * 4000 + " ").status_code == 200
    assert api.run.call_args.args[0] == "x" * 4000


def test_req_s00_25_unknown_user_gets_404(api):
    api.user_exists.return_value = False
    response = post(api)
    assert response.status_code == 404 and response.json() == {"detail": "Unknown user_id"}
    api.check_rate.assert_not_called()
    api.turn.assert_not_called()


def test_req_s00_26_rate_limit_gets_429_with_retry_after(api):
    api.check_rate.return_value = 12
    result = post(api, key="key")
    assert result.status_code == 429 and result.headers["Retry-After"] == "12"
    assert result.json() == {"detail": "Rate limit exceeded"}
    api.replay.assert_not_called()
    api.turn.assert_not_called()


@pytest.mark.parametrize("step", ["claim", "replay"])
def test_req_s00_27_stored_response_is_replayed(api, step):
    stored = dict(response="answer", agents=[], sources=[], ticket_id=None, request_id="old", attended_by="agent")
    getattr(api, step).return_value = stored
    response = post(api, " original ", key="key")
    assert response.status_code == 200 and response.headers["Idempotent-Replay"] == "true"
    assert response.json() == stored | {"response": "restored"}
    api.replay.assert_called_once_with(*KEY)
    if step == "claim":
        api.claim.assert_called_once_with(*KEY)
        order(api, "replay", "begin", "claim", "restore", "end")
    else:
        api.turn.assert_not_called()
    for fn in (api.run, api.resume, api.save, api.remember, api.active_ticket):
        fn.assert_not_called()


@pytest.mark.parametrize("step", ["claim", "replay"])
def test_req_s00_28_key_with_another_body_gets_422(api, step):
    getattr(api, step).side_effect = chat.gate.KeyConflict
    result = post(api, key="key")
    assert result.status_code == 422 and result.json() == {
        "detail": [{"field": "header.idempotency-key", "error": "Key was used with another request body"}]
    }
    api.active_ticket.assert_not_called()


def test_req_s00_29_response_is_remembered_before_restore(api):
    for key in ("", "k" * 65):
        assert post(api, key=key).status_code == 422
    assert post(api).status_code == 200
    for fn in (api.replay, api.claim, api.remember):
        fn.assert_not_called()
    api.reset_mock()
    result = post(api, key="key")
    assert result.json()["response"] == "restored"
    api.remember.assert_called_once_with(*KEY, result.json() | {"response": "answer"})
    order(api, "replay", "begin", "claim", "active_ticket", "remember", "restore", "end")


def test_req_s00_58_unfinished_key_gets_409(api):
    api.claim.side_effect = chat.gate.Unfinished
    result = post(api, key="key")
    assert result.status_code == 409 and result.json() == {
        "detail": "Idempotency-Key was used by a request that did not finish. Send the message again with a new key."
    }
    for fn in (api.active_ticket, api.run, api.resume, api.remember, api.save):
        fn.assert_not_called()


def test_req_s00_30_busy_turn_gets_503(api):
    api.turn.side_effect = chat.gate.Busy
    result = post(api)
    assert result.status_code == 503 and result.headers["Retry-After"] == "5"
    assert result.json() == {"detail": "A previous message is still being processed"}
    api.run.assert_not_called()


@pytest.mark.parametrize("step", ["turn", "check_rate", "replay", "claim"])
def test_req_s00_30_unavailable_gate_gets_503(api, step):
    getattr(api, step).side_effect = chat.gate.Unavailable
    result = post(api, key="key")
    assert result.status_code == 503 and result.json() == {"detail": "Service unavailable"}
    api.run.assert_not_called()


def test_req_s00_31_expired_ticket_is_closed_before_the_agents_answer(api):
    api.active_ticket.return_value = TICKET
    api.is_expired.return_value = True
    response = post(api)
    api.fixed.assert_called_once_with("ticket_expired", "", language="es", ticket_id=PROTOCOL, hours=12)
    api.resume.assert_called_once_with(
        ServiceEvent("expiry", PROTOCOL, notice="notice"), RequestContext(USER, response.json()["request_id"], "pinned")
    )
    api.resolve.assert_called_once_with(USER, pinned_conversation_id=None)
    order(api, "resume", "resolve", "run")


def test_req_s00_32_graph_receives_masked_message_and_context(api):
    result = post(api)
    rid = result.headers["X-Request-Id"]
    assert result.json() == dict(
        response="restored", agents=["support"], sources=["url"], ticket_id=None, attended_by="agent", request_id=rid
    )
    api.mask.assert_called_once_with("original", USER)
    api.run.assert_called_once_with("masked", RequestContext(USER, rid, "conversation"))
    order(api, "begin", "resolve", "mask", "run", "end")
    api.resume.assert_not_called()


def test_req_s00_33_open_ticket_stores_message_and_acknowledges(api):
    api.active_ticket.return_value = TICKET
    api.resolve.return_value = "pinned"
    result = post(api).json()
    api.resolve.assert_called_once_with(USER, pinned_conversation_id="pinned")
    api.leave_handoff.assert_called_once_with("masked")
    api.resume.assert_called_once_with(
        ServiceEvent("merchant_message", PROTOCOL, "masked"), RequestContext(USER, result["request_id"], "pinned")
    )
    api.fixed.assert_called_once_with("handoff_ack", "masked", language="es")
    assert result == dict(
        response="notice",
        agents=[],
        sources=[],
        ticket_id=PROTOCOL,
        attended_by="human",
        request_id=result["request_id"],
    )
    assert api.save.call_args.args[2] == "human_service"
    order(api, "enter", "leave_handoff", "resume", "exit")


def test_req_s00_33_merchant_leaves_the_human_service(api):
    api.active_ticket.return_value = TICKET
    api.leave_handoff.return_value = True

    def resume(event, context):
        api.active_ticket.return_value = None
        api.pending.return_value = [TicketMessage(1, PROTOCOL, "agent", event.notice, NOW, None)]

    api.resume.side_effect = resume
    result = post(api).json()
    api.fixed.assert_called_once_with("handoff_closed", "masked", language="es", ticket_id=PROTOCOL)
    api.resume.assert_called_once_with(
        ServiceEvent("merchant_close", PROTOCOL, notice="notice"),
        RequestContext(USER, result["request_id"], "conversation"),
    )
    order(api, "resume", "add_event", "pending")
    api.add_event.assert_called_once_with("handoff_left")
    assert result == dict(
        response="notice", agents=[], sources=[], ticket_id=None, attended_by="agent", request_id=result["request_id"]
    )
    api.run.assert_not_called()
    api.pending.return_value = []
    assert post(api).status_code == 200
    api.run.assert_called_once()


@pytest.mark.parametrize(
    "message",
    [
        "gn-20261212-ab12cd34",
        "nºGN-20261212-AB12CD34",
        "_GN-20261212-AB12CD34_",
        PROTOCOL + " gn-20261212-ab12cd34",
        "gn-20261213-aa11bb22",
    ],
)
def test_req_s00_33_only_the_active_protocol_allows_exit(api, message):
    api.active_ticket.return_value = TICKET
    api.leave_handoff.return_value = True
    result = post(api, message).json()
    api.run.assert_not_called()
    api.resume.assert_called_once()
    event = api.resume.call_args.args[0]
    if message.upper() == PROTOCOL:
        api.leave_handoff.assert_called_once_with("masked")
        assert event == ServiceEvent("merchant_close", PROTOCOL, notice="notice")
        api.add_event.assert_called_once_with("handoff_left")
    else:
        api.leave_handoff.assert_not_called()
        api.add_event.assert_not_called()
        assert event == ServiceEvent("merchant_message", PROTOCOL, text="masked")
        api.fixed.assert_called_once_with("handoff_ack", "masked", language="es")
        assert result["ticket_id"] == PROTOCOL and result["response"] == "notice"


def test_req_s00_34_pending_messages_come_before_the_answer(api):
    api.pending.return_value = MESSAGES
    assert post(api).json()["response"] == "first\n\nsecond\n\nrestored"
    api.restore.assert_called_once_with("first\n\nsecond\n\nanswer", USER)
    order(api, "run", "pending", "restore")
    api.pending.return_value = []
    api.run.return_value = GraphResult("", [], [], None)
    assert post(api).json()["response"] == ""
    api.mark_delivered.assert_called_once_with([1, 2])


def test_req_s00_35_delivery_mark_is_last(api):
    api.pending.return_value = MESSAGES
    assert post(api, key="key").status_code == 200
    order(api, "remember", "restore", "mark_delivered", "save")
    api.restore.side_effect = RuntimeError
    assert post(api, key="other").status_code == 503
    api.mark_delivered.assert_called_once_with([1, 2])


@pytest.mark.parametrize("step", ["run", "resume", "remember", "restore", "mark_delivered"])
def test_req_s00_36_failure_gets_503_and_error_metrics(api, caplog, step):
    if step == "resume":
        api.active_ticket.return_value = TICKET
    api.pending.return_value = MESSAGES
    getattr(api, step).side_effect = RuntimeError("hidden")
    result = post(api, key="key")
    assert result.status_code == 503 and result.headers["Retry-After"] == "5"
    assert result.json() == {"detail": "The assistant is temporarily unavailable"}
    api.save.assert_called_once()
    assert api.save.call_args.kwargs == {"outcome": "error"}
    assert any(r.msg == "chat_failed" and r.error_type == "RuntimeError" and r.user_id == USER for r in caplog.records)
    assert "hidden" not in caplog.text


def test_req_s00_36_failed_error_metrics_keep_the_503(api, caplog):
    api.run.side_effect = api.save.side_effect = RuntimeError
    assert post(api).status_code == 503
    assert "metrics_save_failed" in caplog.text
    assert api.save.call_args.kwargs == {"outcome": "error"}


@pytest.mark.parametrize("same", [True, False])
def test_req_s00_36_failure_cancels_the_proposal_of_the_request(api, same):
    api.restore.side_effect = RuntimeError
    api.proposal.side_effect = lambda user: SimpleNamespace(request_id=current_request_id() if same else "other")
    api.cancel.side_effect = RuntimeError
    assert post(api).status_code == 503
    assert api.cancel.call_args_list == ([call(USER)] if same else [])


def test_req_s00_36_failure_before_conversation_saves_no_metrics(api):
    api.resolve.side_effect = api.proposal.side_effect = RuntimeError
    assert post(api).status_code == 503
    api.save.assert_not_called()


def test_req_s00_37_metrics_row_is_saved(api, monkeypatch):
    def early_arrival():
        return datetime.now(UTC) - timedelta(seconds=2)

    monkeypatch.setitem(app.dependency_overrides, chat.arrival_time, early_arrival)
    result = post(api)
    api.enter.assert_called_once_with("api")
    order(api, "enter", "run", "exit", "save")
    api.save.assert_called_once()
    assert api.save.call_args.args[:4] == (result.headers["X-Request-Id"], "conversation", "chat", api.usage)
    assert api.save.call_args.args[4] >= 2000
    assert api.save.call_args.kwargs.get("outcome", "ok") == "ok"


def test_req_s00_37_metrics_failure_keeps_the_response(api, caplog):
    api.save.side_effect = RuntimeError
    result = post(api)
    assert result.status_code == 200 and result.json()["response"] == "restored"
    assert "metrics_save_failed" in caplog.text


def test_req_s00_38_chat_log_has_no_message_text(api, caplog):
    with caplog.at_level(logging.INFO):
        post(api)
    (record,) = [r for r in caplog.records if r.msg == "chat_request"]
    assert (
        record.user_id,
        record.conversation_id,
        record.attended_by,
        record.agents,
        record.sources,
        record.latency_ms,
    ) == (USER, "conversation", "agent", ["support"], 1, api.save.call_args.args[4])
    for text in ("original", "restored", "masked", "answer"):
        assert text not in str(vars(record))


@pytest.mark.parametrize("expired", [True, False])
def test_req_s00_39_pending_route_delivers_once(api, expired):
    api.active_ticket.return_value = TICKET
    api.is_expired.return_value = expired
    api.pending.return_value = MESSAGES

    def deliver(ids):
        api.pending.return_value = []

    api.mark_delivered.side_effect = deliver
    api.restore.side_effect = lambda text, user: text.upper()
    result = api.client.get("/chat/pending?user_id=other")
    api.user_exists.assert_called_once_with(USER)
    api.check_rate.assert_called_once_with(USER)
    api.pending.assert_called_once_with(USER)
    if expired:
        api.resume.assert_called_once_with(
            ServiceEvent("expiry", PROTOCOL, notice="notice"),
            RequestContext(USER, result.headers["X-Request-Id"], "pinned"),
        )
    else:
        api.resume.assert_not_called()
    assert result.json() == dict(
        messages=[
            dict(author="operator", text=m.text.upper(), created_at=NOW.isoformat().replace("+00:00", "Z"))
            for m in MESSAGES
        ],
        ticket_id=None if expired else PROTOCOL,
        attended_by="agent" if expired else "human",
    )
    order(api, "begin", "active_ticket", "pending", "restore", "restore", "mark_delivered", "end")
    assert api.client.get("/chat/pending").json()["messages"] == []
    api.mark_delivered.assert_called_once_with([1, 2])
    api.run.assert_not_called()
    api.user_exists.return_value = False
    assert api.client.get("/chat/pending").status_code == 404
    api.user_exists.return_value = True
    api.check_rate.return_value = 12
    assert api.client.get("/chat/pending").status_code == 429
    api.check_rate.return_value = 0
    for error in (chat.gate.Busy, chat.gate.Unavailable):
        api.turn.side_effect = error
        assert api.client.get("/chat/pending").status_code == 503
