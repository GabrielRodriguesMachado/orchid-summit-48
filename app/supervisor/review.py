import json
import os
from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import partial
from time import perf_counter
from typing import cast, get_args

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from app.common import (
    AgentName,
    MetricsEvent,
    NextStep,
    Route,
    SupervisorVerdict,
    get_logger,
    get_settings,
    guard_prompt,
    local_today,
)
from app.metrics import add_event

from .prompts import GROUNDING, REQUEST, SYSTEM

logger = get_logger(__name__)
CLAUDE = "claude-haiku-5-5"


def model_name() -> str:
    return CLAUDE if os.getenv("ANTHROPIC_API_KEY") else get_settings().chat_model


def _models(model: BaseChatModel | None) -> list[tuple[str, Callable[[], BaseChatModel]]]:
    if model is not None:
        return [(type(model).__name__, lambda: model)]
    models: list[tuple[str, Callable[[], BaseChatModel]]] = []
    if os.getenv("ANTHROPIC_API_KEY"):
        anthropic = cast(Callable[..., ChatAnthropic], ChatAnthropic)
        models.append(
            (
                CLAUDE,
                partial(anthropic, model=CLAUDE, max_tokens=8192, reasoning_effort="high", timeout=15, max_retries=0),
            )
        )
    name = get_settings().chat_model
    models.append(
        (name, partial(ChatOpenAI, model=name, reasoning_effort="medium", timeout=15, max_retries=0 if models else 1))
    )
    return models


def _parse(text: str) -> SupervisorVerdict:
    data = json.loads(text[text.index("{") : text.rindex("}") + 1])
    step = data.get("next")
    if step not in get_args(NextStep):
        raise ValueError
    route = None
    if step == "replan":
        route = data.get("route")
        if route not in ("knowledge", "general", "support", "support_knowledge"):
            raise ValueError
    reason = data.get("reason")
    return SupervisorVerdict(step, reason if isinstance(reason, str) else "", route=route)


def _supported(model: BaseChatModel, human: HumanMessage) -> bool:
    try:
        reply = model.invoke([SystemMessage(guard_prompt(GROUNDING)), human])
        return reply.text.strip() == "SUPPORTED"
    except Exception as error:
        logger.warning("grounding_failed", extra={"error_type": type(error).__name__})
        return False


def review(
    message: str,
    draft: str,
    agents: Sequence[AgentName],
    evidence: Sequence[str],
    history: Sequence[str],
    *,
    route: Route,
    model: BaseChatModel | None = None,
) -> SupervisorVerdict | None:
    start = perf_counter()
    system = SystemMessage(guard_prompt(SYSTEM))
    human = HumanMessage(
        REQUEST.format(
            today=local_today().isoformat(),
            history="\n".join(history) if history else "(none)",
            evidence="\n".join(evidence) if evidence else "(none)",
            agents=", ".join(agents),
            route=route,
            message=message,
            draft=draft,
        )
    )
    verdict = None
    name = ""
    for name, create in _models(model):
        try:
            client = create()
            verdict = _parse(client.invoke([system, human]).text)
        except Exception as error:
            logger.warning("supervisor_failed", extra={"model": name, "error_type": type(error).__name__})
            continue
        if verdict.next == "escalate":
            verdict = replace(verdict, supported=_supported(client, human))
        break
    add_event(cast(MetricsEvent, f"verdict_{verdict.next}") if verdict else "supervisor_failure")
    logger.info(
        "supervisor_review",
        extra={
            "next": verdict.next if verdict else "no_verdict",
            "model": name,
            "duration_ms": round((perf_counter() - start) * 1000),
        },
    )
    return verdict
