from collections.abc import Sequence
from time import perf_counter

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from app.common import FIXED_TEXTS, FixedKind, Language, get_logger, get_settings, guard_prompt, local_today

from . import prompts

logger = get_logger(__name__)


def _system(template: str) -> str:
    return guard_prompt(template.format(today=local_today().isoformat()))


def _call(event: str, model: BaseChatModel | None, messages: list[BaseMessage]) -> str:
    if model is None:
        settings = get_settings()
        model = ChatOpenAI(model=settings.chat_model, timeout=settings.model_timeout_seconds, max_retries=1)
    start = perf_counter()
    try:
        return model.invoke(messages).text.strip()
    finally:
        logger.info(event, extra={"duration_ms": (perf_counter() - start) * 1000})


def rewrite(draft: str, sample: str, *, model: BaseChatModel | None = None) -> str:
    human = prompts.HUMAN.format(user_message=sample, draft=draft)
    return _call("personality_rewrite", model, [SystemMessage(_system(prompts.SYSTEM)), HumanMessage(human)])


def repair(text: str, reason: str, evidence: Sequence[str], *, model: BaseChatModel | None = None) -> str:
    human = prompts.REPAIR_HUMAN.format(
        reason=reason, evidence="\n".join(evidence) if evidence else "(none)", text=text
    )
    return _call("personality_repair", model, [SystemMessage(_system(prompts.REPAIR_SYSTEM)), HumanMessage(human)])


def smalltalk(message: str, dialogue: Sequence[BaseMessage], *, model: BaseChatModel | None = None) -> str:
    system = _system(prompts.SMALLTALK_SYSTEM) + "\n" + prompts.CAPABILITIES
    return _call("personality_smalltalk", model, [SystemMessage(system), *dialogue, HumanMessage(message)])


def _classify(sample: str, model: BaseChatModel | None) -> Language:
    code = _call(
        "personality_language", model, [SystemMessage(_system(prompts.LANGUAGE)), HumanMessage(sample)]
    ).lower()
    return code if code in ("pt", "es") else "en"


def language(sample: str, *, model: BaseChatModel | None = None) -> Language:
    return _classify(sample, model)


def fixed(
    kind: FixedKind,
    sample: str,
    *,
    language: Language | None = None,
    model: BaseChatModel | None = None,
    **values: object,
) -> str:
    if language is None:
        try:
            language = _classify(sample, model)
        except Exception as error:
            logger.warning("personality_language_failed", extra={"error_type": type(error).__name__})
            language = "en"
    return FIXED_TEXTS[kind][language].format(**values)
