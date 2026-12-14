import subprocess
import sys
from datetime import date
from unittest.mock import Mock, call

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.common import ServiceEvent, get_settings, guard_prompt
from app.graph import workflow as w
from app.graph.prompts import SUMMARY

FINAL = "final knowledge draft"
NOTE = AIMessage("[Summary of the earlier conversation]\nsummary")


def pair(n):
    return [HumanMessage(str(n)), AIMessage(FINAL)]


def lines(*numbers):
    return "\n".join(f"merchant: {n}\nassistant: {FINAL}" for n in numbers)


def test_req_s08_23_finish_stores_the_request_once(chat):
    chat.run()
    assert [m.text for m in chat.messages()] == [
        "question",
        "",
        "knowledge result",
        "knowledge draft",
        "answer: complete",
        FINAL,
    ]


def test_req_s08_23_failure_stores_nothing(chat):
    chat.run()
    before = chat.messages()
    chat.calls.rewrite.side_effect = [RuntimeError("failed"), "new"]
    with pytest.raises(RuntimeError, match="failed"):
        chat.run(message="failed message")
    assert chat.messages() == before
    assert chat.run().response == "new"
    assert chat.messages()[: len(before)] == before
    assert len(chat.messages()) == len(before) + 6


@pytest.mark.parametrize("case", ["blocked", "leak", "normal"])
def test_req_s08_24_refused_request_is_internal(chat, case):
    if case == "leak":
        chat.calls.check.side_effect = [[w.verify.PROMPT_LEAK_PROBLEM], []]
    chat.run(message="1", blocked=case == "blocked")
    messages = chat.messages()
    assert len(messages) == {"blocked": 2, "leak": 5, "normal": 6}[case]
    if case != "normal":
        assert all(
            m.additional_kwargs == {**m.additional_kwargs, "internal": True, "request_id": chat.ctx.request_id}
            for m in messages
        )
    chat.run(blocked=False)
    assert chat.calls.decide.call_args.args[1] == (pair(1) if case == "normal" else [])


def test_req_s08_25_marks_and_request_id(chat):
    chat.run()
    messages = chat.messages()
    assert [m.additional_kwargs.get("internal") for m in messages] == [None, None, None, True, True, None]
    assert messages[3].additional_kwargs["kept"] == 1
    assert messages[4].name == "supervisor"
    assert all(m.additional_kwargs["request_id"] == chat.ctx.request_id for m in messages)


def test_req_s08_26_model_history_is_dialogue_only(chat):
    chat.limit()
    for n, history in enumerate([[], pair(1), pair(1) + pair(2)], 1):
        chat.run(message=str(n))
        assert chat.calls.decide.call_args.args[1] == chat.calls.knowledge.call_args.args[1] == history
    chat.run("support_knowledge", message="4")
    history = chat.calls.decide.call_args.args[1]
    assert history == chat.calls.knowledge.call_args.args[1] == [NOTE, *pair(3)]
    chat.calls.support.assert_called_once_with("4", history, chat.ctx)
    chat.ctx = chat.context()
    chat.run()
    assert chat.calls.decide.call_args.args[1] == []


def test_req_s08_28_summary_covers_messages_outside_the_window(chat, monkeypatch):
    chat.limit()
    monkeypatch.setattr(w, "local_today", lambda: date(2026, 12, 10))
    for n, count in enumerate([0, 0, 1, 1, 2], 1):
        chat.run(message=str(n))
        assert len(chat.model.calls) == count
        assert chat.state().values["summarized"] == count * 4
    assert chat.state().values["summary"] == "next"
    settings = get_settings()
    assert (
        chat.calls.model.call_args_list
        == [call(model=settings.chat_model, timeout=settings.model_timeout_seconds, max_retries=1)] * 2
    )
    for messages, summary, dialogue in zip(chat.model.calls, ["(none)", "summary"], [lines(1, 2), lines(3, 4)]):
        system, human = messages
        assert isinstance(system, SystemMessage) and system.text == guard_prompt(SUMMARY.format(today="2026-12-10"))
        assert (
            isinstance(human, HumanMessage)
            and human.text == f"Summary so far:\n{summary}\n\nNext messages:\n{dialogue}"
        )


@pytest.mark.parametrize("note", [True, False])
def test_req_s08_28_summary_ends_before_a_merchant_message(chat, note):
    chat.limit(6)
    chat.run(message="1")
    if note:
        chat.run("escalation", "2")
        w.resume(ServiceEvent("expiry", "T1"), chat.ctx)
        expected = lines(1) + "\nmerchant: 2\nassistant: <handoff_opened>\nassistant: note T1"
    else:
        chat.run(message="2")
        chat.run(message="3")
        expected = lines(1, 2, 3)
    chat.run(message="4")
    assert len(chat.model.calls) == 1
    assert chat.model.calls[0][1].text == "Summary so far:\n(none)\n\nNext messages:\n" + expected
    assert chat.state().values["summarized"] == (5 if note else 6)
    chat.run()
    assert chat.calls.decide.call_args.args[1] == [NOTE, *pair(4)]


def test_req_s08_28_mask_summary(chat):
    chat.limit()
    chat.calls.mask.side_effect = lambda text, user: "masked"
    for n in range(4):
        chat.run(message=str(n))
    chat.calls.mask.assert_called_once_with("summary", chat.ctx.user_id)
    assert chat.calls.decide.call_args.args[1] == [AIMessage("[Summary of the earlier conversation]\nmasked"), *pair(2)]


def test_req_s08_29_summary_failure_keeps_the_request(chat, caplog):
    chat.limit()
    chat.calls.model.side_effect = [RuntimeError(), chat.model]
    for n in range(1, 4):
        assert chat.run(message=str(n)).response == FINAL
    assert chat.messages()[-1].text == FINAL
    assert chat.state().values["summarized"] == 0 and chat.state().values["summary"] == ""
    assert [r.error_type for r in caplog.records if r.msg == "history_summary_failed"] == ["RuntimeError"]
    chat.run()
    assert chat.calls.decide.call_args.args[1] == pair(2) + pair(3)
    assert chat.model.calls[0][1].text == "Summary so far:\n(none)\n\nNext messages:\n" + lines(1, 2, 3)


def test_req_s08_30_setup_twice_and_close(chat, monkeypatch):
    w.close()
    pool = Mock(wraps=w.ConnectionPool)
    monkeypatch.setattr(w, "ConnectionPool", pool)
    w.setup()
    w.setup()
    chat.run()
    assert pool.call_count == 1
    assert pool.call_args.kwargs["min_size"] == 1
    assert pool.call_args.kwargs["max_size"] == get_settings().database_pool_size
    w.close()
    w.close()
    assert chat.transcript() == [dict(role="merchant", text="question"), dict(role="assistant", text=FINAL)]
    assert pool.call_count == 2


def test_req_s08_30_public_function_sets_up(chat):
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from app.graph import clear_history, close; import sys; clear_history(sys.argv[1]); close()",
            chat.ctx.conversation_id,
        ],
        check=True,
    )


def test_req_s08_31_clear_history_keeps_other_conversations(chat):
    chat.limit()
    first = chat.ctx.conversation_id
    for _ in range(3):
        chat.run()
    assert chat.state().values["summary"]
    chat.ctx = chat.context()
    chat.run()
    w.clear_history(first)
    assert not w._graph.get_state(w._config(first)).values
    assert len(chat.transcript()) == 2


def test_req_s08_33_trace_selects_one_request(chat):
    assert not chat.trace()
    chat.run()
    request = chat.ctx.request_id
    chat.run("support")
    assert w.trace(chat.ctx.conversation_id, request) == [
        dict(tool="knowledge", content="knowledge result", artifact={"key": "knowledge"}),
        dict(tool="supervisor", content="answer: complete", artifact=None),
    ]
    assert not w.trace(chat.ctx.conversation_id, "unknown")


def test_req_s08_34_transcript_holds_the_dialogue(chat):
    assert not chat.transcript()
    chat.run(message="first")
    chat.run("off_topic")
    chat.run(message="second")
    assert chat.transcript() == [
        dict(role="merchant", text="first"),
        dict(role="assistant", text=FINAL),
        dict(role="merchant", text="second"),
        dict(role="assistant", text=FINAL),
    ]
