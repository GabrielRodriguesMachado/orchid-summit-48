from collections.abc import Sequence

from langchain_core.language_models import BaseChatModel

from app.common import AgentResult, RequestContext, TicketBrief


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
    raise NotImplementedError
