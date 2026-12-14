from datetime import date
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.common import AgentResult, RequestContext, TicketBrief, get_settings, local_today
from app.escalation import agent
from app.escalation.prompts import BRIEFING

CTX = RequestContext("owner", "request", "conversation")
BRIEF = TicketBrief("merchant_request", "reason", "support", ["support", "knowledge"], "es")


@pytest.fixture
def calls(monkeypatch):
    fake = Mock()
    fake.open_ticket.return_value.ticket_id = "ticket"
    fake.mask.side_effect = lambda text, user: text.replace("example@test.org", "[EMAIL_1]")
    fake.guard_prompt.side_effect = lambda text: "MARK" + text
    monkeypatch.setattr(agent.handoff, "open_ticket", fake.open_ticket)
    monkeypatch.setattr(agent.pii, "mask", fake.mask)
    monkeypatch.setattr(agent, "guard_prompt", fake.guard_prompt)
    monkeypatch.setattr(agent, "ChatOpenAI", fake.chat)
    return fake


def run(model):
    return agent.run(
        CTX,
        BRIEF,
        message="help",
        dialogue=["merchant: hi", "assistant: hello"],
        evidence=["one: a", "two: b"],
        draft="draft",
        model=model,
    )


def test_req_s16_14_escalation_opens_ticket_with_the_briefing(calls, scripted_model):
    model = scripted_model([AIMessage(" Brief ")])
    assert run(model) == AgentResult("", ["escalation"], [], "ticket", [])
    assert model.calls == [
        [
            SystemMessage("MARK" + BRIEFING.format(today=local_today().isoformat())),
            HumanMessage("""RECENT CONVERSATION:
merchant: hi
assistant: hello

MERCHANT'S MESSAGE:
help

REASON OF THE HANDOVER:
merchant_request: reason

AGENTS THAT RAN:
support, knowledge

TOOL RESULTS:
one: a
two: b

DRAFT ANSWER, NOT SENT:
draft"""),
        ]
    ]
    calls.open_ticket.assert_called_once_with(CTX, BRIEF, briefing="Brief")


def test_req_s16_25_mask_generated_briefing(calls, scripted_model):
    run(scripted_model([AIMessage(" example@test.org ")]))
    calls.mask.assert_called_once_with("example@test.org", CTX.user_id)
    calls.open_ticket.assert_called_once_with(CTX, BRIEF, briefing="[EMAIL_1]")


def test_req_s16_25_empty_parts_are_marked(calls, scripted_model):
    model = scripted_model([AIMessage("Brief")])
    agent.run(
        CTX,
        TicketBrief("merchant_request", "reason", "support", [], "es"),
        message="help",
        dialogue=[],
        evidence=[],
        draft="",
        model=model,
    )
    for label in ("RECENT CONVERSATION", "AGENTS THAT RAN", "TOOL RESULTS", "DRAFT ANSWER, NOT SENT"):
        assert label + ":\n(none)" in model.calls[0][1].text


def test_req_s16_25_default_model(calls, scripted_model):
    calls.chat.return_value = scripted_model([AIMessage("Brief")])
    run(None)
    calls.chat.assert_called_once_with(model=get_settings().chat_model, timeout=10, max_retries=0)
    calls.open_ticket.assert_called_once_with(CTX, BRIEF, briefing="Brief")


@pytest.mark.parametrize("fails", [True, False])
def test_req_s16_26_ticket_opens_without_a_briefing(calls, scripted_model, monkeypatch, caplog, fails):
    model = scripted_model([AIMessage("   ")])
    if fails:
        monkeypatch.setattr(type(model), "invoke", Mock(side_effect=TimeoutError("private error")))
    assert run(model).ticket_id == "ticket"
    calls.open_ticket.assert_called_once_with(CTX, BRIEF, briefing=None)
    calls.mask.assert_not_called()
    records = [r for r in caplog.records if r.name == agent.__name__]
    if fails:
        (record,) = records
        assert (record.levelname, record.message, record.error_type) == (
            "WARNING",
            "escalation_briefing_failed",
            "TimeoutError",
        )
        assert "help" not in str(vars(record)) and "private error" not in str(vars(record))
    else:
        assert not records


def test_req_s16_29_briefing_gets_today(calls, scripted_model, monkeypatch):
    monkeypatch.setattr(agent, "local_today", lambda: date(2026, 12, 10))
    calls.guard_prompt.side_effect = lambda text: text
    model = scripted_model([AIMessage("Brief")])
    run(model)
    calls.guard_prompt.assert_called_once_with(BRIEFING.format(today="2026-12-10"))
    assert model.calls[0][0].text.startswith("Today in Brasília is 2026-12-10.")
    assert "{today}" not in model.calls[0][0].text
