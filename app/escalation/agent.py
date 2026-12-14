from collections.abc import Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from app import handoff, pii
from app.common import AgentResult, RequestContext, TicketBrief, get_logger, get_settings, guard_prompt, local_today

from .prompts import BRIEFING, REQUEST

BRIEFING_TIMEOUT_SECONDS = 10


def run(
    context: RequestContext,
    brief: TicketBrief,
    *,
    message: str,
    dialogue: Sequence[str],
    evidence: Sequence[str],
    draft: str,
    model: BaseChatModel | None = None,
) -> AgentResult:
    prompt = guard_prompt(BRIEFING.format(today=local_today().isoformat()))
    request = REQUEST.format(
        history="\n".join(dialogue) or "(none)",
        message=message,
        trigger=brief.trigger,
        reason=brief.reason,
        agents=", ".join(brief.agents) or "(none)",
        evidence="\n".join(evidence) or "(none)",
        draft=draft or "(none)",
    )
    try:
        if model is None:
            model = ChatOpenAI(model=get_settings().chat_model, timeout=BRIEFING_TIMEOUT_SECONDS, max_retries=0)
        text = model.invoke([SystemMessage(prompt), HumanMessage(request)]).text.strip()
        briefing = pii.mask(text, context.user_id) if text else None
    except Exception as error:
        get_logger(__name__).warning("escalation_briefing_failed", extra={"error_type": type(error).__name__})
        briefing = None
    ticket = handoff.open_ticket(context, brief, briefing=briefing)
    return AgentResult("", ["escalation"], [], ticket.ticket_id, [])
