from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.common import (
    AgentResult,
    PendingAction,
    RequestContext,
    RouterDecision,
    SupervisorVerdict,
    Ticket,
    TicketBrief,
    get_settings,
)
from app.graph import workflow as w


@pytest.fixture
def chat(monkeypatch, unique_user_id, scripted_model):
    conversations = []
    calls = Mock()

    def context():
        conversation = str(uuid4())
        conversations.append(conversation)
        return RequestContext(unique_user_id, str(uuid4()), conversation)

    c = SimpleNamespace(
        ctx=context(),
        context=context,
        calls=calls,
        propose=False,
        tickets={},
        model=scripted_model([AIMessage(" summary "), AIMessage("next")]),
    )
    for module, names in [
        (w.actions, "pending cancel confirm"),
        (w.knowledge, "run"),
        (w.support, "run"),
        (w.escalation, "run"),
        (w.router, "decide"),
        (w.metrics, "add_event add_model_usage set_route"),
        (w.tracing, "set_route"),
        (w.verify, "check"),
        (w.supervisor, "review"),
        (w.personality, "rewrite repair language fixed smalltalk"),
        (w.handoff, "get_ticket add_message close close_by_merchant expire history_note"),
        (w.pii, "mask"),
    ]:
        for name in names.split():
            key = module.__name__.split(".")[-1] if name in ("run", "set_route") else name
            monkeypatch.setattr(module, name, getattr(calls, key))
    monkeypatch.setattr(w, "ChatOpenAI", calls.model)
    calls.model.return_value = c.model
    calls.mask.side_effect = lambda text, user: text
    calls.pending.return_value = None
    calls.cancel.side_effect = lambda user: setattr(calls.pending, "return_value", None)
    calls.confirm.return_value = None
    calls.language.return_value = "pt"
    calls.fixed.side_effect = lambda kind, sample, **kwargs: f"<{kind}>"
    calls.smalltalk.return_value = "hello"
    calls.rewrite.side_effect = lambda draft, sample: f"final {draft}"
    calls.repair.side_effect = lambda text, reason, evidence: f"repaired {text}"
    calls.check.return_value = []
    calls.review.return_value = SupervisorVerdict("answer", "complete")
    calls.decide.return_value = RouterDecision("knowledge", 1, {}, False, "router", 2, 3)

    def agent(name, ctx):
        if name == "support" and c.propose:
            now = datetime.now(UTC)
            calls.pending.return_value = PendingAction(
                "id", ctx.user_id, "technical_visit", "reason", ctx.request_id, now, now
            )
        draft = getattr(c, name + "_draft", name + " draft")
        messages = [
            AIMessage("", tool_calls=[dict(name=name, args={}, id=name)]),
            ToolMessage(name + " result", name=name, tool_call_id=name, artifact={"key": name}),
            AIMessage(draft, additional_kwargs={"kept": 1}),
        ]
        return AgentResult(draft, [name], [f"https://{name}", "https://shared"], None, messages)

    calls.knowledge.side_effect = lambda message, history, ctx, **kwargs: agent("knowledge", ctx)
    calls.support.side_effect = lambda message, history, ctx: agent("support", ctx)

    def ticket(protocol="T", brief=None):
        brief = brief or TicketBrief("merchant_request", "help", "escalation", [], "pt")
        c.tickets[protocol] = Ticket(
            protocol, c.ctx.user_id, c.ctx.conversation_id, "open", brief, datetime.now(UTC), None, None, None
        )
        return c.tickets[protocol]

    def opened(ctx, brief, **kwargs):
        protocol = f"T{len(c.tickets) + 1}"
        ticket(protocol, brief)
        return AgentResult("", ["escalation"], [], protocol, [])

    def end(protocol, *args, **kwargs):
        c.tickets[protocol] = replace(c.tickets[protocol], status="closed")

    calls.get_ticket.side_effect = c.tickets.get
    calls.close.side_effect = calls.close_by_merchant.side_effect = calls.expire.side_effect = end
    calls.history_note.side_effect = lambda row: f"note {row.ticket_id}"
    calls.escalation.side_effect = opened
    c.ticket = ticket
    c.end = end

    def run(route="knowledge", message="question", **kwargs):
        c.ctx = replace(c.ctx, request_id=str(uuid4()))
        calls.decide.return_value = replace(calls.decide.return_value, route=route, **kwargs)
        return w.run(message, c.ctx)

    def reviews(*steps):
        calls.review.side_effect = [
            SupervisorVerdict(step, "complete") if isinstance(step, str) else step for step in steps
        ]

    def limit(n=4):
        settings = replace(get_settings(), history_max_messages=n)
        monkeypatch.setattr(w, "get_settings", lambda: settings)

    def timeout():
        monkeypatch.setattr(w, "monotonic", Mock(side_effect=[0, 0] + [100] * 20))

    c.timeout = timeout
    c.limit = limit
    c.run = run
    c.reviews = reviews
    c.state = lambda: w._graph.get_state(w._config(c.ctx.conversation_id))
    c.messages = lambda: c.state().values["messages"]
    c.trace = lambda: w.trace(c.ctx.conversation_id, c.ctx.request_id)
    c.transcript = lambda: w.transcript(c.ctx.conversation_id)
    yield c
    for conversation in conversations:
        w.clear_history(conversation)
