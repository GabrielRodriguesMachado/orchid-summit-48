from types import SimpleNamespace
from unittest.mock import ANY, call

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.common import GraphResult, TicketBrief, get_settings
from app.graph import workflow as w


def test_req_s08_01_result_comes_from_final_state(chat):
    assert chat.run("support_knowledge") == GraphResult(
        "final support draft\n\nknowledge draft",
        ["support", "knowledge"],
        ["https://support", "https://shared", "https://knowledge"],
        None,
    )
    assert chat.run(blocked=True) == GraphResult("<refusal>", [], [], None)


@pytest.mark.parametrize("blocked", [False, True])
def test_req_s08_02_route_reports_pending_action_and_usage(chat, blocked):
    chat.propose = True
    chat.run("support")
    f = chat.calls
    f.decide.assert_called_once_with("question", [], pending_action=False)
    f.reset_mock()
    chat.run(blocked=blocked)
    assert f.decide.call_args.kwargs == {"pending_action": True}
    f.cancel.assert_not_called()
    f.add_model_usage.assert_called_once_with("route", "router", 2, 3, ANY)
    for report in (f.metrics, f.tracing):
        report.assert_called_once_with("blocked" if blocked else "knowledge")


def test_req_s08_02_chat_router_uses_automatic_usage(chat):
    chat.run(model=None)
    chat.calls.add_model_usage.assert_not_called()
    chat.calls.metrics.assert_called_once_with("knowledge")
    chat.calls.tracing.assert_called_once_with("knowledge")


@pytest.mark.parametrize(
    "route,path",
    [
        ("knowledge", ["knowledge"]),
        ("general", ["knowledge"]),
        ("support", ["support"]),
        ("support_knowledge", ["support", "knowledge"]),
        ("escalation", ["escalation", "fixed"]),
        ("smalltalk", ["smalltalk"]),
        ("off_topic", ["fixed"]),
        ("clarify", ["fixed"]),
        ("confirm_action", ["confirm", "fixed"]),
        ("decline_action", ["cancel", "fixed"]),
        ("blocked", ["fixed"]),
    ],
)
def test_req_s08_03_route_chooses_first_node(chat, route, path):
    if route in ("confirm_action", "decline_action"):
        propose(chat)
    result = chat.run(None if route == "blocked" else route, blocked=route == "blocked")
    assert [
        name
        for name, _, _ in chat.calls.mock_calls
        if name in {"knowledge", "support", "escalation", "smalltalk", "confirm", "cancel", "fixed"}
    ] == path
    if route == "clarify":
        assert result == GraphResult("<clarify>", [], [], None)
        chat.calls.add_event.assert_called_once_with("clarified")


@pytest.mark.parametrize(
    "route,blocked,kind",
    [("off_topic", True, "refusal"), ("support", True, "refusal"), ("off_topic", False, "redirect")],
)
def test_req_s08_04_refuse_uses_fixed_text(chat, route, blocked, kind):
    assert chat.run(route, blocked=blocked) == GraphResult(f"<{kind}>", [], [], None)
    chat.calls.fixed.assert_called_once_with(kind, "question")
    chat.calls.add_event.assert_called_once_with("refused")
    for fake in (chat.calls.support, chat.calls.knowledge, chat.calls.check, chat.calls.review):
        fake.assert_not_called()


@pytest.mark.parametrize(
    "problems,text", [([], "hello"), (["amount"], "<unconfirmed>"), ([w.verify.PROMPT_LEAK_PROBLEM], "<refusal>")]
)
def test_req_s08_05_smalltalk_is_checked_and_not_reviewed(chat, problems, text):
    chat.run("clarify")
    chat.calls.check.return_value = problems
    assert chat.run("smalltalk", "hi") == GraphResult(text, [], [], None)
    chat.calls.smalltalk.assert_called_once_with("hi", [HumanMessage("question"), AIMessage("<clarify>")])
    chat.calls.check.assert_called_once_with(
        "hello", [], ["merchant: question", "assistant: <clarify>", "merchant: hi"], user_id=chat.ctx.user_id
    )
    chat.calls.review.assert_not_called()
    chat.calls.repair.assert_not_called()


def propose(chat):
    chat.propose = True
    sample = chat.run("support").response
    chat.calls.reset_mock()
    return sample


def test_req_s08_06_confirm_answers_with_protocol(chat):
    sample = propose(chat)
    chat.calls.confirm.return_value = SimpleNamespace(protocol="P")
    assert chat.run("confirm_action").response == "<action_done>"
    chat.calls.confirm.assert_called_once_with(chat.ctx)
    chat.calls.fixed.assert_called_once_with("action_done", sample, protocol="P")


def test_req_s08_06_missing_proposal_answers_expired(chat):
    sample = propose(chat)
    assert chat.run("confirm_action").response == "<action_expired>"
    chat.calls.fixed.assert_called_once_with("action_expired", sample)


def test_req_s08_07_decline_cancels(chat):
    sample = propose(chat)
    assert chat.run("decline_action").response == "<action_declined>"
    chat.calls.cancel.assert_called_once_with(chat.ctx.user_id)
    chat.calls.fixed.assert_called_once_with("action_declined", sample)
    chat.calls.confirm.assert_not_called()


@pytest.mark.parametrize("human", [True, False])
@pytest.mark.parametrize(
    "route,kind",
    [("confirm_action", "action_done"), ("confirm_action", "action_expired"), ("decline_action", "action_declined")],
)
def test_req_s08_36_action_reply_opens_the_ticket_that_was_asked(chat, human, route, kind):
    propose(chat)
    f = chat.calls
    if kind == "action_done":
        f.confirm.return_value = SimpleNamespace(protocol="P")
    result = chat.run(route, human=human)
    text = f"<{kind}>"
    if human:
        assert result == GraphResult(text + "\n\n<handoff_opened>", ["escalation"], [], "T1")
        assert f.escalation.call_args.args == (chat.ctx, TicketBrief("merchant_request", "question", route, [], "pt"))
        assert f.escalation.call_args.kwargs["draft"] == text
        assert f.escalation.call_args.kwargs["dialogue"] == [
            "merchant: question",
            "assistant: final support draft\n\n<action_proposed>",
        ]
        f.add_event.assert_called_once_with("escalated")
    else:
        assert result == GraphResult(text, [], [], None)
        f.escalation.assert_not_called()
    assert chat.messages()[-1].text == result.response
    assert all("internal" not in m.additional_kwargs for m in chat.messages()[-2:])
    for fake in (f.review, f.check, f.knowledge, f.support):
        fake.assert_not_called()


def test_req_s08_08_request_never_confirms_its_own_proposal(chat):
    chat.propose = True
    chat.run("support")
    chat.calls.confirm.assert_not_called()


@pytest.mark.parametrize("failure", [False, True])
def test_req_s08_19_language_failure_uses_english(chat, caplog, failure):
    if failure:
        chat.calls.language.side_effect = RuntimeError
    chat.timeout()
    assert chat.run("escalation").ticket_id == "T1"
    language = "en" if failure else "pt"
    assert chat.calls.escalation.call_args.args[1].language == language
    chat.calls.fixed.assert_called_once_with(
        "handoff_opened", "question", language=language, ticket_id="T1", hours=get_settings().ticket_expiry_hours
    )
    assert [r.error_type for r in caplog.records if r.msg == "graph_language_failed"] == (
        ["RuntimeError"] if failure else []
    )


def test_req_s08_19_escalation_opens_ticket_with_brief(chat):
    assert chat.run("escalation") == GraphResult("<handoff_opened>", ["escalation"], [], "T1")
    chat.calls.escalation.assert_called_once_with(
        chat.ctx,
        TicketBrief("merchant_request", "question", "escalation", [], "pt"),
        message="question",
        dialogue=[],
        evidence=[],
        draft="",
    )


@pytest.mark.parametrize("own", [False, True])
def test_req_s08_20_own_proposal_adds_question(chat, own):
    chat.propose = own
    text = "final support draft"
    result = chat.run("support")
    assert result.response == chat.messages()[-1].text == text + ("\n\n<action_proposed>" if own else "")
    assert chat.calls.review.call_args.args[1] == chat.calls.check.call_args.args[0] == text
    if own:
        chat.calls.fixed.assert_called_once_with("action_proposed", text, minutes=get_settings().action_expiry_minutes)


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("ending", ["leak", "escalate", None])
def test_req_s08_21_other_endings_cancel_own_proposal(chat, ending, own):
    chat.propose = own
    if ending == "leak":
        chat.calls.check.return_value = [w.verify.PROMPT_LEAK_PROBLEM]
    else:
        chat.reviews(ending)
    assert "<action_proposed>" not in chat.run("support").response
    assert chat.calls.cancel.call_args_list == ([call(chat.ctx.user_id)] if own else [])


@pytest.mark.parametrize("case", ["normal", "refused", "new", "failed"])
def test_req_s08_22_proposal_counts_only_for_the_next_message(chat, case):
    f = chat.calls
    if case == "failed":
        chat.propose = True
        f.rewrite.side_effect = RuntimeError
        with pytest.raises(RuntimeError):
            chat.run("support")
    else:
        propose(chat)
        if case == "new":
            chat.ctx = chat.context()
        else:
            chat.run("off_topic" if case == "refused" else "clarify")
            assert f.decide.call_args.kwargs["pending_action"]
            f.cancel.assert_not_called()
    f.reset_mock()
    chat.run("clarify")
    f.cancel.assert_called_once_with(chat.ctx.user_id)
    assert [name for name, _, _ in f.mock_calls][:3] == ["pending", "cancel", "decide"]
    assert not f.decide.call_args.kwargs["pending_action"]
    f.confirm.assert_not_called()
