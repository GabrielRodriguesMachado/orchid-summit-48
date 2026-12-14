from collections.abc import Sequence
from dataclasses import replace
from threading import Lock
from time import monotonic
from typing import Literal, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage, trim_messages
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, StateSnapshot, interrupt
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

from app import (
    actions,
    escalation,
    handoff,
    knowledge,
    metrics,
    personality,
    pii,
    router,
    supervisor,
    support,
    tracing,
    verify,
)
from app.common import (
    PLANS,
    AgentName,
    AgentResult,
    GraphResult,
    RequestContext,
    Route,
    ServiceEvent,
    Ticket,
    TicketBrief,
    get_logger,
    get_settings,
    guard_prompt,
    local_today,
)

from .prompts import SUMMARY, SUMMARY_NOTE, SUMMARY_REQUEST

log = get_logger(__name__)


class GraphInput(TypedDict):
    message: str


class State(MessagesState):
    message: str
    summary: str
    summarized: int
    history: list[BaseMessage]
    deadline: float
    route: Route | None
    blocked: bool
    human: bool
    replanned: bool
    records: list[BaseMessage]
    evidence: list[str]
    support_draft: str | None
    knowledge_draft: str | None
    repairs: int
    reason: str
    response: str
    agents: list[AgentName]
    sources: list[str]
    ticket_id: str | None


def _dialogue(messages: Sequence[BaseMessage]) -> list[BaseMessage]:
    result: list[BaseMessage] = []
    for message in messages:
        if message.additional_kwargs.get("internal"):
            continue
        if isinstance(message, HumanMessage):
            result.append(HumanMessage(message.text))
        elif isinstance(message, AIMessage) and message.text and not message.tool_calls:
            result.append(AIMessage(message.text))
    return result


def _role(message: BaseMessage) -> str:
    return "merchant" if isinstance(message, HumanMessage) else "assistant"


def _lines(messages: Sequence[BaseMessage]) -> list[str]:
    return [f"{_role(m)}: {m.text}" for m in messages]


def _new_plan() -> dict[str, object]:
    return dict(
        agents=[], sources=[], evidence=[], response="", support_draft=None, knowledge_draft=None, repairs=0, reason=""
    )


def _route(state: State, runtime: Runtime[RequestContext]):
    deadline = monotonic() + get_settings().request_deadline_seconds
    user = runtime.context.user_id
    proposal = actions.pending(user)
    if proposal:
        last = next(
            (
                m.additional_kwargs["request_id"]
                for m in reversed(state["messages"])
                if "request_id" in m.additional_kwargs
            ),
            None,
        )
        if proposal.request_id != last:
            actions.cancel(user)
            proposal = None
    summary = state.get("summary", "")
    summarized = state.get("summarized", 0)
    history = trim_messages(
        _dialogue(state["messages"])[summarized:],
        strategy="last",
        start_on="human",
        max_tokens=get_settings().history_max_messages,
        token_counter=len,
    )
    if summary:
        history.insert(0, AIMessage(SUMMARY_NOTE.format(summary=summary)))
    start = monotonic()
    decision = router.decide(state["message"], history, pending_action=proposal is not None)
    if decision.model is not None:
        metrics.add_model_usage(
            "route", decision.model, decision.input_tokens, decision.output_tokens, int((monotonic() - start) * 1000)
        )
    route = "blocked" if decision.blocked else decision.route
    assert route is not None
    metrics.set_route(route)
    tracing.set_route(route)
    log.info("graph_run", extra=dict(route=decision.route, blocked=decision.blocked, history_messages=len(history)))
    return dict(
        **_new_plan(),
        deadline=deadline,
        route=decision.route,
        blocked=decision.blocked,
        human=decision.human,
        summary=summary,
        summarized=summarized,
        history=history,
        replanned=False,
        records=[],
        ticket_id=None,
    )


def _first(state: State) -> Literal["refuse", "clarify", "smalltalk", "action", "support", "knowledge", "escalation"]:
    route = state["route"]
    if state["blocked"] or route == "off_topic":
        return "refuse"
    if route in ("clarify", "smalltalk"):
        return route
    if route in ("confirm_action", "decline_action"):
        return "action"
    assert route is not None
    return PLANS[route][0]


def _own(state: State, context: RequestContext) -> bool:
    if "support" not in state["agents"]:
        return False
    proposal = actions.pending(context.user_id)
    return proposal is not None and proposal.request_id == context.request_id


def _cancel(state: State, context: RequestContext) -> None:
    if _own(state, context):
        actions.cancel(context.user_id)


def _messages(state: State, context: RequestContext, response: str, *, refused: bool = False):
    messages = [HumanMessage(state["message"]), *state["records"], AIMessage(response)]
    marks: dict[str, object] = {"request_id": context.request_id}
    if refused:
        marks["internal"] = True
    return [m.model_copy(update={"additional_kwargs": {**m.additional_kwargs, **marks}}) for m in messages]


def _refuse(state: State, runtime: Runtime[RequestContext]):
    _cancel(state, runtime.context)
    kind = "redirect" if state["route"] == "off_topic" and not state["blocked"] else "refusal"
    response = personality.fixed(kind, state["message"])
    metrics.add_event("refused")
    return dict(
        response=response, agents=[], sources=[], messages=_messages(state, runtime.context, response, refused=True)
    )


def _clarify(state: State):
    metrics.add_event("clarified")
    return {"response": personality.fixed("clarify", state["message"])}


def _action(state: State, runtime: Runtime[RequestContext]) -> Command[Literal["finish", "escalation"]]:
    sample = next((m.text for m in reversed(state["history"]) if isinstance(m, AIMessage)), state["message"])
    if state["route"] == "decline_action":
        actions.cancel(runtime.context.user_id)
        response = personality.fixed("action_declined", sample)
    elif request := actions.confirm(runtime.context):
        response = personality.fixed("action_done", sample, protocol=request.protocol)
    else:
        response = personality.fixed("action_expired", sample)
    return Command(update={"response": response}, goto="escalation" if state["human"] else "finish")


def _agent_update(state: State, result: AgentResult):
    *messages, draft = result.messages
    messages.append(draft.model_copy(update={"additional_kwargs": {**draft.additional_kwargs, "internal": True}}))
    return dict(
        agents=list(dict.fromkeys(state["agents"] + result.agents)),
        sources=list(dict.fromkeys(state["sources"] + result.sources)),
        records=state["records"] + messages,
        evidence=state["evidence"] + [f"{m.name}: {m.text}" for m in messages if isinstance(m, ToolMessage)],
    )


def _support(state: State, runtime: Runtime[RequestContext]) -> Command[Literal["knowledge", "personality"]]:
    result = support.run(state["message"], state["history"], runtime.context)
    return Command(
        update={**_agent_update(state, result), "support_draft": result.draft},
        goto="knowledge" if state["route"] == "support_knowledge" else "personality",
    )


def _knowledge(state: State, runtime: Runtime[RequestContext]):
    result = knowledge.run(
        state["message"],
        state["history"],
        runtime.context,
        findings=state["response"] if state["repairs"] else state["support_draft"],
        web=state["route"] == "general",
    )
    return {**_agent_update(state, result), "knowledge_draft": result.draft}


def _checked(
    state: State, context: RequestContext, text: str, origin: Literal["rewrite", "repair", "smalltalk"]
) -> Command[Literal["refuse", "repair", "unconfirmed", "supervisor", "finish"]]:
    problems = verify.check(
        text, state["evidence"], [*_lines(state["history"]), f"merchant: {state['message']}"], user_id=context.user_id
    )
    update: dict[str, object] = {"response": text}
    if origin == "repair":
        update["repairs"] = state["repairs"] + 1
    if not problems:
        return Command(update=update, goto="finish" if origin == "smalltalk" else "supervisor")
    if verify.PROMPT_LEAK_PROBLEM in problems:
        goto = "refuse"
    elif origin == "rewrite" and not state["repairs"] and monotonic() < state["deadline"]:
        goto = "repair"
        update["reason"] = "\n".join(problems)
    else:
        goto = "unconfirmed"
    log.info("graph_check", extra=dict(problems=[p.partition(":")[0] for p in problems], goto=goto))
    return Command(update=update, goto=goto)


def _smalltalk(state: State, runtime: Runtime[RequestContext]):
    return _checked(state, runtime.context, personality.smalltalk(state["message"], state["history"]), "smalltalk")


def _personality(state: State, runtime: Runtime[RequestContext]):
    if state["repairs"]:
        adding_support = state["agents"][-1] == "support"
        draft = state["support_draft"] if adding_support else state["knowledge_draft"]
        text = state["response"]
        if draft and draft.strip():
            part = personality.rewrite(draft, state["message"])
            text = part + "\n\n" + text if adding_support else text + "\n\n" + part
    else:
        draft = "\n\n".join(d for d in (state["support_draft"], state["knowledge_draft"]) if d is not None)
        text = personality.rewrite(draft, state["message"])
    return _checked(state, runtime.context, text, "rewrite")


def _repair(state: State, runtime: Runtime[RequestContext]):
    text = personality.repair(state["response"], state["reason"], state["evidence"])
    metrics.add_event("repaired")
    return _checked(state, runtime.context, text, "repair")


def _unconfirmed_text(state: State, context: RequestContext) -> str:
    _cancel(state, context)
    metrics.add_event("unconfirmed")
    return personality.fixed("unconfirmed", state["message"])


def _unconfirmed(state: State, runtime: Runtime[RequestContext]):
    return dict(response=_unconfirmed_text(state, runtime.context), sources=[], ticket_id=None)


def _supervisor(
    state: State, runtime: Runtime[RequestContext]
) -> Command[Literal["finish", "repair", "unconfirmed", "support", "knowledge"]]:
    message = state["message"]
    assert state["route"] is not None
    verdict = supervisor.review(
        message, state["response"], state["agents"], state["evidence"], _lines(state["history"]), route=state["route"]
    )
    step = verdict.next if verdict else "no_verdict"
    record = f"{step}: {verdict.reason}" if verdict else step
    update: dict[str, object] = {}
    goto = "finish"
    if verdict is None:
        goto = "unconfirmed"
    elif step == "escalate":
        text = state["response"]
        if not verdict.supported:
            text = _unconfirmed_text(state, runtime.context)
            update["sources"] = []
        if not verdict.supported or not _own(state, runtime.context):
            update["response"] = text + "\n\n" + personality.fixed("handoff_offer", message)
            metrics.add_event("handoff_offered")
    elif step == "revise":
        if state["repairs"] < 2 and monotonic() < state["deadline"]:
            goto = "repair"
            update["reason"] = verdict.reason
        else:
            goto = "unconfirmed"
    elif step in ("support", "knowledge"):
        if step not in state["agents"] and monotonic() < state["deadline"]:
            goto = step
        elif not _own(state, runtime.context):
            update["response"] = state["response"] + "\n\n" + personality.fixed("partial_answer", message)
            metrics.add_event("partial_answer")
    elif step == "replan":
        route = verdict.route
        if (
            not state["replanned"]
            and route in ("knowledge", "general", "support", "support_knowledge")
            and route != state["route"]
            and monotonic() < state["deadline"]
        ):
            _cancel(state, runtime.context)
            metrics.add_event("replanned")
            update.update(_new_plan(), route=route, replanned=True)
            record = f"replan to {route}: {verdict.reason}"
            goto = PLANS[route][0]
            assert goto != "escalation"
        else:
            goto = "unconfirmed"
    update["records"] = [*state["records"], AIMessage(record, name="supervisor", additional_kwargs={"internal": True})]
    log.info("graph_supervisor", extra=dict(next=step, goto=goto))
    return Command(update=update, goto=goto)


def _escalation(state: State, runtime: Runtime[RequestContext]):
    message = state["message"]
    try:
        language = personality.language(message)
    except Exception as exc:
        log.warning("graph_language_failed", extra={"error_type": type(exc).__name__})
        language = "en"
    _cancel(state, runtime.context)
    assert state["route"] is not None
    brief = TicketBrief("merchant_request", message, state["route"], state["agents"], language)
    result = escalation.run(
        runtime.context,
        brief,
        message=message,
        dialogue=_lines(state["history"]),
        evidence=state["evidence"],
        draft=state["response"],
    )
    opened = personality.fixed(
        "handoff_opened",
        message,
        language=language,
        ticket_id=result.ticket_id,
        hours=get_settings().ticket_expiry_hours,
    )
    metrics.add_event("escalated")
    response = state["response"] + "\n\n" + opened if state["response"] else opened
    return dict(response=response, agents=[*state["agents"], "escalation"], sources=[], ticket_id=result.ticket_id)


def _finish(state: State, runtime: Runtime[RequestContext]):
    settings = get_settings()
    response = state["response"]
    if _own(state, runtime.context):
        response += "\n\n" + personality.fixed("action_proposed", response, minutes=settings.action_expiry_minutes)
    messages = _messages(state, runtime.context, response)
    update: dict[str, object] = dict(messages=messages, response=response)
    dialogue = _dialogue([*state["messages"], *messages])[state["summarized"] :]
    limit = settings.history_max_messages
    if len(dialogue) <= limit or monotonic() >= state["deadline"]:
        return update
    count = len(dialogue) - limit // 2
    while count < len(dialogue) and not isinstance(dialogue[count], HumanMessage):
        count += 1
    prompt = guard_prompt(SUMMARY.format(today=local_today().isoformat()))
    request = SUMMARY_REQUEST.format(summary=state["summary"] or "(none)", dialogue="\n".join(_lines(dialogue[:count])))
    try:
        model = ChatOpenAI(model=settings.chat_model, timeout=settings.model_timeout_seconds, max_retries=1)
        reply = model.invoke([SystemMessage(prompt), HumanMessage(request)])
    except Exception as exc:
        log.warning("history_summary_failed", extra={"error_type": type(exc).__name__})
        return update
    update.update(summary=pii.mask(reply.text.strip(), runtime.context.user_id), summarized=state["summarized"] + count)
    return update


def _after_finish(state: State) -> Literal["human_service", "__end__"]:
    return "human_service" if state["ticket_id"] else "__end__"


def _human_service(state: State, runtime: Runtime[RequestContext]) -> Command[Literal["human_service", "service_end"]]:
    resumed = interrupt({"ticket_id": state["ticket_id"]})
    ticket_id = state["ticket_id"]
    event = runtime.context.service_event
    if not ticket_id or resumed != ticket_id or (event and event.ticket_id != ticket_id):
        raise ValueError("Invalid service event")
    if event:
        match event.kind:
            case "merchant_message":
                handoff.add_message(ticket_id, "merchant", event.text)
                return Command(goto="human_service")
            case "operator_message":
                handoff.add_message(ticket_id, "operator", event.text, operator_id=event.operator_id)
                return Command(goto="human_service")
            case "merchant_close":
                handoff.close_by_merchant(ticket_id, event.notice)
            case "operator_close":
                handoff.close(ticket_id, event.text, closed_by=event.operator_id, notice=event.notice)
            case "expiry":
                handoff.expire(ticket_id, event.notice)
    return Command(goto="service_end")


def _ticket(ticket_id: str, context: RequestContext) -> Ticket:
    ticket = handoff.get_ticket(ticket_id)
    if (
        not ticket
        or ticket.ticket_id != ticket_id
        or ticket.user_id != context.user_id
        or ticket.conversation_id != context.conversation_id
    ):
        raise ValueError("Invalid service ticket")
    return ticket


def _service_end(state: State, runtime: Runtime[RequestContext]):
    ticket = _ticket(state["ticket_id"] or "", runtime.context)
    if ticket.status == "open":
        raise ValueError("Service is still open")
    note = AIMessage(handoff.history_note(ticket), additional_kwargs={"request_id": runtime.context.request_id})
    return dict(messages=[note], ticket_id=None)


def _compile(saver: PostgresSaver):
    graph = StateGraph(State, context_schema=RequestContext, input_schema=GraphInput)
    graph.add_node("route", _route)
    graph.add_node("refuse", _refuse)
    graph.add_node("smalltalk", _smalltalk, destinations=("finish", "unconfirmed", "refuse"))
    graph.add_node("clarify", _clarify)
    graph.add_node("action", _action)
    graph.add_node("support", _support)
    graph.add_node("knowledge", _knowledge)
    graph.add_node("personality", _personality, destinations=("supervisor", "repair", "unconfirmed", "refuse"))
    graph.add_node("repair", _repair, destinations=("supervisor", "unconfirmed", "refuse"))
    graph.add_node("supervisor", _supervisor)
    graph.add_node("unconfirmed", _unconfirmed)
    graph.add_node("escalation", _escalation)
    graph.add_node("finish", _finish)
    graph.add_node("human_service", _human_service)
    graph.add_node("service_end", _service_end)
    graph.add_edge(START, "route")
    graph.add_conditional_edges("route", _first)
    graph.add_edge("knowledge", "personality")
    for node in ("clarify", "unconfirmed", "escalation"):
        graph.add_edge(node, "finish")
    graph.add_conditional_edges("finish", _after_finish)
    graph.add_edge("refuse", END)
    graph.add_edge("service_end", END)
    return graph.compile(checkpointer=saver)


_lock = Lock()
_pool: ConnectionPool[Connection[DictRow]] | None = None


def setup() -> None:
    global _pool, _graph, _saver
    with _lock:
        if _pool is not None:
            return
        settings = get_settings()
        pool: ConnectionPool[Connection[DictRow]] = ConnectionPool(
            settings.database_url,
            min_size=1,
            max_size=settings.database_pool_size,
            open=True,
            kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
        )
        try:
            _saver = PostgresSaver(pool)
            _saver.setup()
            _graph = _compile(_saver)
        except Exception:
            pool.close()
            raise
        _pool = pool


def close() -> None:
    global _pool
    with _lock:
        if _pool is not None:
            _pool.close()
            _pool = None


def _config(conversation_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": conversation_id}}


def _pause(state: StateSnapshot, ticket_id: str) -> Command:
    if (
        state.next != ("human_service",)
        or len(state.interrupts) != 1
        or state.values.get("ticket_id") != ticket_id
        or state.interrupts[0].value != {"ticket_id": ticket_id}
    ):
        raise ValueError("Invalid service pause")
    return Command(resume={state.interrupts[0].id: ticket_id})


def _reconcile(context: RequestContext, event: ServiceEvent | None = None):
    setup()
    config = _config(context.conversation_id)
    config["metadata"] = {"request_id": context.request_id}
    state = _graph.get_state(config)
    if not state.interrupts and state.next in (("human_service",), ("service_end",)):
        _graph.invoke(None, config, context=context)
        state = _graph.get_state(config)
    if state.interrupts:
        ticket_id = state.values.get("ticket_id")
        if not ticket_id:
            raise ValueError("Missing service ticket")
        command = _pause(state, ticket_id)
        if _ticket(ticket_id, context).status == "open":
            if event is None or event.ticket_id != ticket_id:
                raise ValueError("Service is waiting for its own event")
            return config, command
        _graph.invoke(command, config, context=replace(context, service_event=None))
    if event is None:
        return config, None
    if _ticket(event.ticket_id, context).status != "open":
        raise ValueError("Service has ended")
    _graph.update_state(config, {"ticket_id": event.ticket_id}, as_node="finish")
    _graph.invoke(None, config, context=context)
    return config, _pause(_graph.get_state(config), event.ticket_id)


def run(message: str, context: RequestContext) -> GraphResult:
    config, _ = _reconcile(context)
    result = _graph.invoke({"message": message}, config, context=context)
    return GraphResult(result["response"], result["agents"], result["sources"], result["ticket_id"])


def resume(event: ServiceEvent, context: RequestContext) -> None:
    config, command = _reconcile(context, event)
    _graph.invoke(command, config, context=replace(context, service_event=event))


def clear_history(conversation_id: str) -> None:
    setup()
    _saver.delete_thread(conversation_id)


def _stored(conversation_id: str) -> list[BaseMessage]:
    setup()
    return _graph.get_state(_config(conversation_id)).values.get("messages", [])


def trace(conversation_id: str, request_id: str) -> list[dict[str, object]]:
    items = []
    for message in _stored(conversation_id):
        if message.additional_kwargs.get("request_id") != request_id:
            continue
        if isinstance(message, ToolMessage):
            items.append(dict(tool=message.name, content=message.text, artifact=message.artifact))
        elif (
            isinstance(message, AIMessage)
            and message.name == "supervisor"
            and message.additional_kwargs.get("internal")
        ):
            items.append(dict(tool="supervisor", content=message.text, artifact=None))
    return items


def transcript(conversation_id: str) -> list[dict[str, str]]:
    return [dict(role=_role(m), text=m.text) for m in _dialogue(_stored(conversation_id))]
