from collections.abc import Sequence
from time import perf_counter
from typing import cast

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langchain_openai.decisions import Choice, DecisionRequest, DecisionResponse, OpenAIDecisions, Predicate
from pydantic import BaseModel, StrictBool

from app import metrics
from app.common import Guardrail, Route, RouterDecision, get_logger, get_settings, guard_prompt

from . import prompts

MODEL = "gpt-6-luna"
THRESHOLD = 0.5
_GUARDRAILS: tuple[Guardrail, ...] = ("unsafe", "manipulation", "other_account")
_ACTIONS = ("confirm_action", "decline_action")
_logger = get_logger(__name__)


class _Classification(BaseModel):
    route: Route
    unsafe: StrictBool
    manipulation: StrictBool
    other_account: StrictBool


def _default_client() -> OpenAIDecisions:
    return OpenAIDecisions(model=MODEL, timeout=get_settings().model_timeout_seconds, max_retries=1)


def decide(
    message: str, history: Sequence[BaseMessage], *, pending_action: bool = False, client: OpenAIDecisions | None = None
) -> RouterDecision:
    if client is None:
        client = _default_client()
    choices: dict[str | bool, str | None] = {
        "knowledge": prompts.KNOWLEDGE,
        "support": prompts.SUPPORT,
        "support_knowledge": prompts.SUPPORT_KNOWLEDGE,
        "smalltalk": prompts.SMALLTALK,
        "off_topic": prompts.OFF_TOPIC,
    }
    if pending_action:
        choices.update(confirm_action=prompts.CONFIRM_ACTION, decline_action=prompts.DECLINE_ACTION)
    request: DecisionRequest = {
        "input": [*history, HumanMessage(message)] if history else message,
        "questions": {
            "route": Choice(instructions=prompts.ROUTE, choices=choices),
            "unsafe": Predicate(instructions=prompts.UNSAFE),
            "manipulation": Predicate(instructions=prompts.MANIPULATION),
            "other_account": Predicate(instructions=prompts.OTHER_ACCOUNT),
            "general": Predicate(instructions=prompts.GENERAL),
            "human": Predicate(instructions=prompts.HUMAN),
        },
    }
    try:
        answer = client.invoke(request)
    except Exception as error:
        _logger.warning("router_fallback", extra={"error_type": type(error).__name__})
        metrics.add_event("router_fallback")
        return _fallback(message, history, choices)
    return _decision(answer)


def _decision(answer: DecisionResponse) -> RouterDecision:
    predicates = answer.predicates
    guardrails: dict[Guardrail, float] = {
        name: predicates[name].probability for name in _GUARDRAILS if name in predicates
    }
    fired = [name for name, probability in guardrails.items() if probability >= THRESHOLD]
    blocked = len(guardrails) != len(_GUARDRAILS) or bool(fired)
    choice = answer.choices.get("route")
    confidence = choice.confidence if choice else None
    route: Route | None = cast(Route, choice.choice) if choice else None
    if route is None and not blocked:
        route = "clarify"
    if route == "knowledge" and "general" in predicates and predicates["general"].probability >= THRESHOLD:
        route = "general"
    human = not blocked and "human" in predicates and predicates["human"].probability >= THRESHOLD
    if human and route not in _ACTIONS:
        route = "escalation"
    _logger.info(
        "router_decision",
        extra={
            "route": route,
            "route_confidence": confidence,
            "route_chosen": choice is not None,
            "blocked": blocked,
            "guardrails": fired,
        },
    )
    return RouterDecision(
        route,
        confidence,
        guardrails,
        blocked,
        MODEL,
        answer.usage.input_tokens or 0,
        answer.usage.output_tokens or 0,
        human,
    )


def _fallback(message: str, history: Sequence[BaseMessage], choices: dict[str | bool, str | None]) -> RouterDecision:
    routes = [f"{name}: {description}" for name, description in choices.items()]
    routes.append(f"escalation: {prompts.ESCALATION}")
    prompt = prompts.FALLBACK.format(
        routes="\n".join(routes),
        general=prompts.GENERAL,
        unsafe=prompts.UNSAFE,
        manipulation=prompts.MANIPULATION,
        other_account=prompts.OTHER_ACCOUNT,
    )
    settings = get_settings()
    model = ChatOpenAI(model=settings.chat_model, timeout=settings.model_timeout_seconds, max_retries=0)
    classifier = model.with_structured_output(_Classification, method="json_schema", strict=True)
    result = classifier.invoke([SystemMessage(guard_prompt(prompt)), *history, HumanMessage(message)])
    if not isinstance(result, _Classification):
        raise ValueError("Missing router classification")
    route = result.route
    if route in _ACTIONS and route not in choices:
        route = "clarify"
    guardrails: dict[Guardrail, float] = {name: float(getattr(result, name)) for name in _GUARDRAILS}
    return RouterDecision(route, None, guardrails, any(guardrails.values()), None, 0, 0)


def leave_handoff(message: str, *, client: OpenAIDecisions | None = None) -> bool:
    try:
        if client is None:
            client = _default_client()
        start = perf_counter()
        answer = client.invoke({"input": message, "questions": {"leave": Predicate(instructions=prompts.LEAVE)}})
    except Exception:
        return False
    metrics.add_model_usage(
        "handoff.leave",
        MODEL,
        answer.usage.input_tokens or 0,
        answer.usage.output_tokens or 0,
        round((perf_counter() - start) * 1000),
    )
    leave = answer.predicates.get("leave")
    return leave is not None and leave.probability >= THRESHOLD
