import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import ANY, MagicMock, Mock, call

import pytest

from app.actions import PROPOSED, cancel, confirm, pending, propose
from app.common import PendingAction, RequestContext

CONTEXT = RequestContext("merchant-id", "request-id", "conversation-id")
REASON = "card machine of the bakery does not start"


@pytest.fixture
def proposal():
    now = datetime.now(UTC)
    return PendingAction(
        "3f2a9c1e-7b64-4d0a-9e1f-5a6b7c8d9e0f",
        CONTEXT.user_id,
        "technical_visit",
        REASON,
        "previous-request",
        now,
        now + timedelta(minutes=15),
    )


@pytest.fixture
def calls(monkeypatch, proposal):
    fake = Mock()
    fake.pending_action.return_value = proposal
    fake.connection.return_value = MagicMock()
    fake.connection.return_value.__enter__.return_value = object()
    for name in (
        "put_pending_action",
        "pending_action",
        "delete_pending_action",
        "add_service_request",
        "audit",
        "connection",
    ):
        monkeypatch.setattr(f"app.actions.visits.{name}", getattr(fake, name))
    return fake


def test_req_s21_01_propose_stores_and_returns_fixed_text(calls):
    assert propose(CONTEXT, REASON) == PROPOSED
    assert (
        PROPOSED
        == "PROPOSAL CREATED: technical visit to check the merchant's card machine and repair or replace it. Nothing is scheduled yet."
    )
    assert calls.mock_calls == [call.put_pending_action(CONTEXT.user_id, "technical_visit", REASON, CONTEXT.request_id)]


def test_req_s21_02_reason_loses_marker_numbers(calls):
    unchanged = " [CARD ****1234] [note_1] [PHONE]"
    propose(CONTEXT, "call [PHONE_1] or [EMAIL_12], CPF [CPF_3]" + unchanged)
    calls.put_pending_action.assert_called_once_with(
        CONTEXT.user_id, "technical_visit", "call [PHONE] or [EMAIL], CPF [CPF]" + unchanged, CONTEXT.request_id
    )


def test_req_s21_03_pending_returns_expired_proposal(calls, proposal):
    expired = replace(proposal, expires_at=datetime.now(UTC) - timedelta(minutes=1))
    calls.pending_action.side_effect = [expired, None]
    assert pending(CONTEXT.user_id) is expired
    assert pending(CONTEXT.user_id) is None
    assert calls.mock_calls == [call.pending_action(CONTEXT.user_id)] * 2


@pytest.mark.parametrize("existed", [True, False])
def test_req_s21_04_cancel_tells_whether_a_proposal_existed(calls, existed):
    calls.delete_pending_action.return_value = existed
    assert cancel(CONTEXT.user_id) is existed
    assert calls.mock_calls == [call.delete_pending_action(CONTEXT.user_id)]


def test_req_s21_05_confirm_without_proposal_writes_nothing(calls):
    calls.pending_action.return_value = None
    assert confirm(CONTEXT) is None
    assert calls.mock_calls == [call.pending_action(CONTEXT.user_id)]


def test_req_s21_06_expired_proposal_is_deleted(calls, proposal):
    now = datetime.now(UTC)
    calls.pending_action.return_value = replace(proposal, expires_at=now - timedelta(seconds=1))
    assert confirm(CONTEXT) is None
    assert calls.mock_calls == [call.pending_action(CONTEXT.user_id), call.delete_pending_action(CONTEXT.user_id)]
    calls.pending_action.return_value = replace(proposal, expires_at=now + timedelta(minutes=1))
    confirm(CONTEXT)
    calls.add_service_request.assert_called_once()


def test_req_s21_07_confirm_runs_steps_in_one_transaction(calls, proposal):
    conn = calls.connection.return_value.__enter__.return_value
    assert confirm(CONTEXT) is calls.add_service_request.return_value
    protocol = calls.add_service_request.call_args.args[1]
    assert calls.mock_calls == [
        call.pending_action(CONTEXT.user_id),
        call.connection(),
        call.connection().__enter__(),
        call.add_service_request(proposal, protocol, conn=conn),
        call.audit(actor=CONTEXT.user_id, role="merchant", action="action_executed", target=protocol, conn=conn),
        call.delete_pending_action(CONTEXT.user_id, conn=conn),
        call.connection().__exit__(None, None, None),
    ]


def test_req_s21_08_protocol_uses_local_date_and_action_id(calls, proposal):
    first = replace(proposal, created_at=datetime(2026, 12, 14, 1, 30, tzinfo=UTC))
    second = replace(first, action_id="abcdef12" + first.action_id[8:])
    calls.pending_action.side_effect = [first, first, second]
    for _ in range(3):
        confirm(CONTEXT)
    assert [entry.args[1] for entry in calls.add_service_request.call_args_list] == [
        "VT-20261213-3F2A9C1E",
        "VT-20261213-3F2A9C1E",
        "VT-20261213-ABCDEF12",
    ]


@pytest.mark.parametrize("step", ["add_service_request", "audit", "delete_pending_action"])
def test_req_s21_09_failed_step_rolls_back(calls, step, caplog):
    error = RuntimeError()
    getattr(calls, step).side_effect = error
    with caplog.at_level(logging.INFO), pytest.raises(RuntimeError) as caught:
        confirm(CONTEXT)
    assert caught.value is error
    assert calls.mock_calls[-2][0] == step
    assert calls.mock_calls[-1] == call.connection().__exit__(RuntimeError, error, ANY)
    assert "action_executed" not in caplog.messages


def test_req_s21_10_logs_hold_no_reason(calls, proposal, caplog):
    with caplog.at_level(logging.INFO, logger="app.actions.visits"):
        propose(CONTEXT, REASON)
        confirm(CONTEXT)
        calls.pending_action.return_value = replace(proposal, expires_at=datetime.now(UTC) - timedelta(seconds=1))
        confirm(CONTEXT)
    assert caplog.messages == ["action_proposed", "action_executed", "action_expired"]
    standard = vars(logging.makeLogRecord({})).keys() | {"message", "asctime"}
    kind = {"kind": "technical_visit"}
    assert [
        {key: value for key, value in vars(record).items() if key not in standard} for record in caplog.records
    ] == [
        kind,
        {**kind, "protocol": calls.add_service_request.call_args.args[1]},
        kind,
    ]
    assert all(not record.args for record in caplog.records)
