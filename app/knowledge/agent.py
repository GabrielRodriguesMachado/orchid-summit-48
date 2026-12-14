from collections.abc import Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage

from app.common import AgentResult, RequestContext


def run(
    message: str,
    history: Sequence[BaseMessage],
    context: RequestContext,
    *,
    findings: str | None = None,
    web: bool = True,
    model: BaseChatModel | None = None,
) -> AgentResult:
    raise NotImplementedError
