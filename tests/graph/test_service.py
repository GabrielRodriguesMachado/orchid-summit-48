from dataclasses import replace
from unittest.mock import Mock, call
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.runtime import Runtime

from app.common import ServiceEvent
from app.graph import workflow as w


def send(chat, kind="merchant_message", protocol="T1", text="masked"):
    chat.ctx = replace(chat.ctx, request_id=str(uuid4()))
    w.resume(ServiceEvent(kind, protocol, text, "operator", "notice"), chat.ctx)


def test_req_s08_37_open_once_and_pause(chat):
    chat.run("clarify")
    assert not chat.state().next
    chat.run("escalation")
    opening = chat.messages()
    assert [m.text for m in opening[-2:]] == ["question", "<handoff_opened>"]
    with pytest.raises(ValueError):
        chat.run()
    for kind in ("merchant_message", "operator_message"):
        send(chat, kind)
        assert chat.state().next == ("human_service",)
        assert [i.value for i in chat.state().interrupts] == [{"ticket_id": "T1"}]
        assert chat.messages() == opening
    assert chat.calls.escalation.call_count == 1
    assert chat.calls.decide.call_count == 2
    assert chat.calls.add_event.call_args_list == [call("clarified"), call("escalated")]


@pytest.mark.parametrize("case", ["missing", "user", "conversation", "other", "stale"])
def test_req_s08_38_reject_before_invoke(chat, case, monkeypatch):
    chat.run("escalation")
    ticket = chat.tickets["T1"]
    if case == "missing":
        chat.tickets.clear()
    elif case == "user":
        chat.tickets["T1"] = replace(ticket, user_id="other")
    elif case == "conversation":
        chat.tickets["T1"] = replace(ticket, conversation_id="other")
    elif case == "other":
        chat.ticket("T2")
    else:
        send(chat, "expiry")
        chat.run("escalation")
    invoke = Mock(wraps=w._graph.invoke)
    monkeypatch.setattr(w._graph, "invoke", invoke)
    with pytest.raises(ValueError):
        send(chat, protocol="T2" if case == "other" else "T1")
    invoke.assert_not_called()
    chat.calls.add_message.assert_not_called()


@pytest.mark.parametrize("returned,protocol", [("old", "T1"), ("T1", "old")])
def test_req_s08_38_compare_after_interrupt(chat, monkeypatch, returned, protocol):
    monkeypatch.setattr(w, "interrupt", lambda payload: returned)
    event = ServiceEvent("merchant_message", protocol)
    with pytest.raises(ValueError):
        w._human_service({"ticket_id": "T1"}, Runtime(context=replace(chat.ctx, service_event=event)))
    chat.calls.add_message.assert_not_called()


@pytest.mark.parametrize("case", ["payload", "count", "next", "state"])
def test_req_s08_38_wrong_saved_payload(chat, monkeypatch, case):
    chat.run("escalation")
    state = chat.state()
    if case == "payload":
        state = state._replace(interrupts=(replace(state.interrupts[0], value={"ticket_id": "T1", "extra": 1}),))
    elif case == "count":
        state = state._replace(interrupts=state.interrupts * 2)
    elif case == "next":
        state = state._replace(next=("service_end",))
    else:
        state = state._replace(values={"ticket_id": "other"})
    monkeypatch.setattr(w._graph, "get_state", lambda config: state)
    invoke = Mock()
    monkeypatch.setattr(w._graph, "invoke", invoke)
    with pytest.raises(ValueError):
        send(chat)
    invoke.assert_not_called()


@pytest.mark.parametrize("ending", ["merchant_close", "operator_close", "expiry"])
def test_req_s08_39_service_events(chat, ending):
    chat.run("escalation")
    f = chat.calls
    f.reset_mock()
    send(chat, text="merchant text")
    send(chat, "operator_message", text="operator text")
    assert f.add_message.call_args_list == [
        call("T1", "merchant", "merchant text"),
        call("T1", "operator", "operator text", operator_id="operator"),
    ]
    send(chat, ending)
    assert [c for c in f.mock_calls if c[0] in ("close", "expire", "close_by_merchant")] == [
        {
            "merchant_close": call.close_by_merchant("T1", "notice"),
            "operator_close": call.close("T1", "masked", closed_by="operator", notice="notice"),
            "expiry": call.expire("T1", "notice"),
        }[ending]
    ]
    assert not chat.state().next and chat.state().values["ticket_id"] is None
    assert [m.text for m in chat.messages()] == ["question", "<handoff_opened>", "note T1"]
    assert chat.messages()[-1].additional_kwargs == {"request_id": chat.ctx.request_id}
    for fake in (f.decide, f.knowledge, f.support, f.review, f.check, f.escalation):
        fake.assert_not_called()


def test_req_s08_39_failed_event_is_not_replayed(chat):
    chat.run("escalation")
    chat.calls.close.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        send(chat, "operator_close")
    send(chat, text="new")
    chat.calls.add_message.assert_called_once_with("T1", "merchant", "new")
    assert chat.calls.close.call_count == 1
    assert chat.state().interrupts


def enter(chat, entry):
    if entry == "resume":
        with pytest.raises(ValueError):
            send(chat)
    else:
        chat.run()
        assert chat.calls.decide.call_args.args[1][-1].text == "note T1"
    assert [m.text for m in chat.messages()].count("note T1") == 1
    assert not chat.state().next
    chat.calls.add_message.assert_not_called()


@pytest.mark.parametrize("entry", ["run", "resume"])
@pytest.mark.parametrize("failed", [True, False])
def test_req_s08_40_reconcile_before_entry(chat, entry, failed):
    chat.run("escalation")
    if failed:

        def committed(protocol, *args, **kwargs):
            chat.end(protocol)
            raise RuntimeError

        chat.calls.close.side_effect = committed
        with pytest.raises(RuntimeError):
            send(chat, "operator_close")
    else:
        chat.end("T1")
    enter(chat, entry)
    assert chat.calls.close.call_count == int(failed)
    chat.calls.expire.assert_not_called()


@pytest.mark.parametrize("entry", ["run", "resume"])
def test_req_s08_40_pending_end(chat, entry):
    chat.run("escalation")
    chat.calls.history_note.side_effect = [RuntimeError(), "note T1"]
    with pytest.raises(RuntimeError):
        send(chat, "expiry")
    assert chat.state().next == ("service_end",)
    enter(chat, entry)
    chat.calls.expire.assert_called_once_with("T1", "notice")


@pytest.mark.parametrize("entry", ["run", "resume"])
def test_req_s08_40_service_node_without_its_pause(chat, entry):
    chat.run("clarify")
    chat.ticket("T1")
    chat.end("T1")
    w._graph.update_state(w._config(chat.ctx.conversation_id), {"ticket_id": "T1"}, as_node="finish")
    assert chat.state().next == ("human_service",) and not chat.state().interrupts
    enter(chat, entry)


@pytest.mark.parametrize("history", [True, False])
def test_req_s08_41_restore_missing_pause(chat, history):
    if history:
        chat.run("clarify")
    chat.ticket("T1")
    chat.calls.reset_mock()
    send(chat)
    assert chat.state().interrupts[0].value == {"ticket_id": "T1"}
    assert [m.text for m in chat.messages()] == (["question", "<clarify>"] if history else [])
    chat.calls.add_message.assert_called_once_with("T1", "merchant", "masked")
    chat.calls.escalation.assert_not_called()
    chat.calls.add_event.assert_not_called()
    send(chat, "expiry")
    assert chat.transcript()[-1] == dict(role="assistant", text="note T1")


def test_req_s08_31_erase_pause(chat):
    chat.run("escalation")
    w.clear_history(chat.ctx.conversation_id)
    assert not chat.state().values and not chat.state().next and not chat.state().interrupts


def test_req_s08_32_note_enters_the_dialogue(chat):
    chat.run("escalation")
    send(chat, "merchant_close")
    assert not chat.state().next
    assert chat.transcript()[-1] == dict(role="assistant", text="note T1")
    chat.run()
    assert chat.calls.decide.call_args.args[1] == [
        HumanMessage("question"),
        AIMessage("<handoff_opened>"),
        AIMessage("note T1"),
    ]


@pytest.mark.parametrize("case", ["missing", "user", "conversation", "open"])
def test_req_s08_32_invalid_ticket_cannot_add_note(chat, case):
    ticket = chat.ticket()
    if case == "missing":
        chat.tickets.clear()
    elif case != "open":
        chat.tickets["T"] = replace(ticket, status="closed", **{case + "_id": "other"})
    with pytest.raises(ValueError):
        w._service_end({"ticket_id": "T"}, Runtime(context=chat.ctx))
    chat.calls.history_note.assert_not_called()


def test_req_s08_38_resume_passes_only_protocol_in_command(chat, monkeypatch):
    w.setup()
    invoke = Mock(wraps=w._graph.invoke)
    monkeypatch.setattr(w._graph, "invoke", invoke)
    chat.run("escalation")
    config = {"configurable": {"thread_id": chat.ctx.conversation_id}, "metadata": {"request_id": chat.ctx.request_id}}
    invoke.assert_called_once_with({"message": "question"}, config, context=chat.ctx)
    pause = chat.state().interrupts[0]
    invoke.reset_mock()
    send(chat)
    config["metadata"] = {"request_id": chat.ctx.request_id}
    event = ServiceEvent("merchant_message", "T1", "masked", "operator", "notice")
    invoke.assert_called_once_with(
        w.Command(resume={pause.id: "T1"}), config, context=replace(chat.ctx, service_event=event)
    )
