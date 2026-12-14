import logging
from unittest.mock import call

import pytest

from app.common import GraphResult, SupervisorVerdict
from app.graph import workflow as w

K = "final knowledge draft"
S = "final support draft"
BOTH = S + "\n\nknowledge draft"
PARTIAL = "\n\n<partial_answer>"
OFFER = "\n\n<handoff_offer>"
UNKNOWN = "<unconfirmed>"
KE = "knowledge: knowledge result"
SE = "support: support result"


def replan(route):
    return SupervisorVerdict("replan", "complete", route=route)


@pytest.mark.parametrize("route", ["support_knowledge", "knowledge", "general"])
def test_req_s08_09_agents_run_in_plan_order(chat, route):
    result = chat.run(route)
    both = route == "support_knowledge"
    assert result.agents == (["support", "knowledge"] if both else ["knowledge"])
    assert result.sources.count("https://shared") == 1
    assert [name for name, _, _ in chat.calls.mock_calls if name in ("support", "knowledge")] == result.agents
    if both:
        chat.calls.support.assert_called_once_with("question", [], chat.ctx)
    chat.calls.knowledge.assert_called_once_with(
        "question", [], chat.ctx, findings="support draft" if both else None, web=route == "general"
    )


@pytest.mark.parametrize("route", ["support_knowledge", "knowledge"])
def test_req_s08_10_drafts_are_joined_support_first(chat, route):
    if route == "knowledge":
        chat.reviews("support", "answer")
    assert chat.run(route).response == BOTH
    assert chat.calls.rewrite.call_args == call("support draft\n\nknowledge draft", "question")


@pytest.mark.parametrize(
    "first,second,text",
    [("support", "knowledge", "repaired " + S + "\n\n" + K), ("knowledge", "support", S + "\n\nrepaired " + K)],
)
def test_req_s08_10_extension_after_repair_keeps_the_repaired_text(chat, first, second, text):
    chat.reviews("revise", second, "answer")
    assert chat.run(first).response == chat.calls.check.call_args.args[0] == chat.calls.review.call_args.args[1] == text
    assert chat.calls.rewrite.call_args_list == [call(name + " draft", "question") for name in (first, second)]
    if second == "knowledge":
        assert chat.calls.knowledge.call_args.kwargs["findings"] == "repaired " + S


def test_req_s08_10_extension_after_repair_skips_an_empty_draft(chat):
    chat.support_draft = "  "
    chat.reviews("revise", "support", "answer")
    assert chat.run().response == "repaired " + K
    chat.calls.rewrite.assert_called_once_with("knowledge draft", "question")


def test_req_s08_11_check_receives_evidence_and_dialogue(chat):
    chat.run("clarify", "first")
    chat.run()
    chat.calls.check.assert_called_once_with(
        K, [KE], ["merchant: first", "assistant: <clarify>", "merchant: question"], user_id=chat.ctx.user_id
    )


@pytest.mark.parametrize("again", [True, False])
def test_req_s08_11_problem_is_repaired_once(chat, again):
    problems = ["amount: R$ 9", "code"]
    chat.calls.check.side_effect = [problems, problems if again else []]
    assert chat.run().response == (UNKNOWN if again else "repaired " + K)
    chat.calls.repair.assert_called_once_with(K, "amount: R$ 9\ncode", [KE])
    assert chat.calls.check.call_args.args[0] == "repaired " + K
    assert chat.calls.review.call_count == int(not again)


def test_req_s08_11_prompt_leak_is_refused(chat):
    chat.calls.check.return_value = ["amount", w.verify.PROMPT_LEAK_PROBLEM]
    assert chat.run() == GraphResult("<refusal>", [], [], None)
    chat.calls.repair.assert_not_called()
    chat.calls.review.assert_not_called()


def test_req_s08_12_repair_replaces_text(chat):
    chat.reviews("revise", "answer")
    assert chat.run().response == chat.messages()[-1].text == "repaired " + K
    chat.calls.repair.assert_called_once_with(K, "complete", [KE])
    chat.calls.add_event.assert_called_once_with("repaired")


def test_req_s08_13_review_receives_final_text(chat):
    chat.run(message="first")
    chat.run()
    assert chat.calls.review.call_args_list == [
        call("first", K, ["knowledge"], [KE], [], route="knowledge"),
        call("question", K, ["knowledge"], [KE], ["merchant: first", "assistant: " + K], route="knowledge"),
    ]


@pytest.mark.parametrize(
    "route,steps,text",
    [
        ("knowledge", [None], UNKNOWN),
        ("knowledge", ["answer"], K),
        ("knowledge", ["escalate"], UNKNOWN + OFFER),
        ("knowledge", ["revise", "answer"], "repaired " + K),
        ("knowledge", ["revise", "revise", "answer"], "repaired repaired " + K),
        ("knowledge", ["revise"] * 3, UNKNOWN),
        ("knowledge", ["revise"], UNKNOWN),
        ("support", ["knowledge", "answer"], BOTH),
        ("knowledge", ["support", "support"], BOTH + PARTIAL),
        ("support_knowledge", ["knowledge"], BOTH + PARTIAL),
    ],
)
def test_req_s08_14_verdict_chooses_next_node(chat, route, steps, text):
    chat.reviews(*steps)
    if steps == ["revise"]:
        chat.calls.check.side_effect = [[], ["amount"]]
    assert chat.run(route).response == text
    assert chat.calls.review.call_count == len(steps)
    assert chat.calls.repair.call_count == min(steps.count("revise"), 2)
    if steps == [None]:
        assert chat.trace()[-1]["content"] == "no_verdict"
    if route == "support":
        assert chat.calls.knowledge.call_args.kwargs["findings"] == "support draft"
        assert chat.calls.rewrite.call_count == 2


@pytest.mark.parametrize("supported", [True, False])
def test_req_s08_14_escalate_offers_without_opening(chat, supported):
    chat.reviews(SupervisorVerdict("escalate", "complete", supported))
    result = chat.run()
    assert result.response == (K if supported else UNKNOWN) + OFFER
    assert result.sources == (["https://knowledge", "https://shared"] if supported else [])
    assert result.ticket_id is None
    chat.calls.escalation.assert_not_called()
    assert chat.calls.add_event.call_args_list == ([] if supported else [call("unconfirmed")]) + [
        call("handoff_offered")
    ]


def test_req_s08_14_supported_escalate_keeps_own_proposal(chat):
    chat.propose = True
    chat.reviews(SupervisorVerdict("escalate", "complete", True))
    assert chat.run("support").response == S + "\n\n<action_proposed>"
    chat.calls.add_event.assert_not_called()
    chat.calls.cancel.assert_not_called()


@pytest.mark.parametrize(
    "route,steps,sources",
    [
        ("support_knowledge", ["knowledge"], ["support", "shared", "knowledge"]),
        ("knowledge", ["support", "support"], ["knowledge", "shared", "support"]),
        ("knowledge", ["support"], ["knowledge", "shared"]),
    ],
)
def test_req_s08_15_missing_part_sends_the_text(chat, route, steps, sources):
    if steps == ["support"]:
        chat.timeout()
    chat.reviews(*steps)
    result = chat.run(route)
    assert result.response == chat.messages()[-1].text == (K if len(sources) == 2 else BOTH) + PARTIAL
    assert result.sources == ["https://" + s for s in sources]
    assert chat.calls.support.call_count == int("support" in sources)
    assert chat.calls.knowledge.call_count == 1
    chat.calls.add_event.assert_called_once_with("partial_answer")


def test_req_s08_15_own_proposal_gets_no_partial_notice(chat):
    chat.propose = True
    chat.reviews("support")
    assert chat.run("support").response == S + "\n\n<action_proposed>"
    chat.calls.add_event.assert_not_called()


@pytest.mark.parametrize("case", ["second", "same", "late"])
def test_req_s08_14_refused_replan_gives_unconfirmed(chat, case):
    if case == "late":
        chat.timeout()
    steps = [replan("support")] if case == "second" else []
    chat.reviews(*steps, replan("support" if case == "late" else "knowledge"))
    result = chat.run()
    assert result.response == UNKNOWN and not result.sources
    assert chat.calls.support.call_count == len(steps)
    assert chat.calls.knowledge.call_count == 1
    assert chat.trace()[-1]["content"] == "replan: complete"
    assert chat.calls.add_event.call_args_list == [call("replanned")] * len(steps) + [call("unconfirmed")]


@pytest.mark.parametrize(
    "first,route,agents,text,evidence",
    [
        ("knowledge", "support", ["support"], S, [SE]),
        ("support", "knowledge", ["knowledge"], K, [KE]),
        ("knowledge", "support_knowledge", ["support", "knowledge"], BOTH, [SE, KE]),
        ("knowledge", "general", ["knowledge"], K, [KE]),
    ],
)
def test_req_s08_42_replan_runs_the_new_route_alone(chat, first, route, agents, text, evidence):
    chat.reviews(replan(route), "answer")
    sources = [agents[0], "shared", *agents[1:]]
    assert chat.run(first) == GraphResult(text, agents, ["https://" + s for s in sources], None)
    f = chat.calls
    assert f.review.call_args == call("question", text, agents, evidence, [], route=route)
    assert f.check.call_args.args[1] == evidence
    assert f.knowledge.call_args.kwargs == dict(
        web=route == "general", findings="support draft" if route == "support_knowledge" else None
    )
    f.add_event.assert_called_once_with("replanned")
    f.metrics.assert_called_once_with(first)
    f.tracing.assert_called_once_with(first)
    assert [item["content"] for item in chat.trace()] == [
        first + " result",
        f"replan to {route}: complete",
        *[a + " result" for a in agents],
        "answer: complete",
    ]
    assert [item["text"] for item in chat.transcript()] == ["question", text]


def test_req_s08_42_replan_cancels_the_proposal_of_the_first_plan(chat):
    chat.propose = True
    chat.reviews(replan("knowledge"), "answer")
    assert chat.run("support").response == K
    chat.calls.cancel.assert_called_once_with(chat.ctx.user_id)


def test_req_s08_16_new_plan_has_its_own_repairs_and_extension(chat):
    chat.reviews("revise", "revise", replan("support"), "revise", "knowledge", "revise", "revise")
    assert chat.run().response == UNKNOWN
    assert chat.calls.review.call_count == 7
    assert chat.calls.repair.call_count == 4
    assert chat.calls.support.call_count == 1
    assert chat.calls.knowledge.call_count == 2


def test_req_s08_16_extension_before_and_after_a_replan(chat):
    chat.reviews("support", replan("support"), "knowledge", "answer")
    assert chat.run() == GraphResult(
        BOTH, ["support", "knowledge"], ["https://support", "https://shared", "https://knowledge"], None
    )
    assert chat.calls.support.call_count == chat.calls.knowledge.call_count == 2


@pytest.mark.parametrize(
    "steps", [["support", "revise", "revise", "revise"], ["revise", "support", "revise", "revise"], ["answer"]]
)
def test_req_s08_16_two_repairs_and_one_extension(chat, steps):
    chat.reviews(*steps)
    assert chat.run().response == (K if len(steps) == 1 else UNKNOWN)
    assert chat.calls.knowledge.call_count == 1
    assert chat.calls.support.call_count == steps.count("support")
    assert chat.calls.review.call_count == len(steps)
    assert chat.calls.repair.call_count == min(steps.count("revise"), 2)


@pytest.mark.parametrize("late", [True, False])
@pytest.mark.parametrize("step", ["revise", "support", "problem", "escalate"])
def test_req_s08_17_deadline_stops_optional_steps(chat, step, late):
    chat.limit()
    chat.run("clarify")
    chat.run("clarify")
    if late:
        chat.timeout()
    if step == "problem":
        chat.calls.check.side_effect = [["amount"], []]
    else:
        chat.reviews(step, "answer")
    text = chat.run().response
    assert len(chat.model.calls) == int(not late)
    assert chat.calls.support.call_count == int(step == "support" and not late)
    assert chat.calls.repair.call_count == int(step in ("revise", "problem") and not late)
    if step == "escalate":
        assert text == UNKNOWN + OFFER
    elif step == "support":
        assert text == (K + PARTIAL if late else BOTH)
    else:
        assert text == (UNKNOWN if late else "repaired " + K)


def test_req_s08_18_unconfirmed_has_no_sources_and_no_ticket(chat):
    chat.reviews(None)
    assert chat.run() == GraphResult(UNKNOWN, ["knowledge"], [], None)
    chat.calls.add_event.assert_called_once_with("unconfirmed")
    chat.calls.escalation.assert_not_called()
    assert chat.messages()[-1].text == UNKNOWN
    assert "internal" not in chat.messages()[-1].additional_kwargs


def test_req_s08_27_evidence_holds_every_tool_result_of_the_request(chat):
    chat.run("support_knowledge")
    assert chat.calls.review.call_args.args[3] == [SE, KE]
    chat.run()
    assert chat.calls.review.call_args.args[3] == [KE]


def test_req_s08_35_logs_hold_no_text(chat, caplog):
    caplog.set_level(logging.INFO, logger=w.__name__)
    chat.calls.check.side_effect = [["amount: R$ 9"], []]
    result = chat.run(message="private input")
    run, check, review = [r for r in caplog.records if r.name == w.__name__]
    assert (run.msg, run.route, run.blocked, run.history_messages) == ("graph_run", "knowledge", False, 0)
    assert (check.msg, check.problems, check.goto) == ("graph_check", ["amount"], "repair")
    assert (review.msg, review.next, review.goto) == ("graph_supervisor", "answer", "finish")
    for value in ("private input", "knowledge draft", "knowledge result", result.response, "R$ 9"):
        assert value not in str([vars(r) for r in caplog.records])
