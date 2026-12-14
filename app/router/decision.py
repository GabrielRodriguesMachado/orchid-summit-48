from collections.abc import Sequence

from langchain_core.messages import BaseMessage
from langchain_openai.decisions import OpenAIDecisions

from app.common import RouterDecision


def decide(
    message: str, history: Sequence[BaseMessage], *, pending_action: bool = False, client: OpenAIDecisions | None = None
) -> RouterDecision:
    raise NotImplementedError


def leave_handoff(message: str, *, client: OpenAIDecisions | None = None) -> bool:
    raise NotImplementedError
