from collections.abc import Sequence

from langchain_core.language_models import BaseChatModel

from app.common import AgentName, Route, SupervisorVerdict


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
    raise NotImplementedError


def model_name() -> str:
    raise NotImplementedError
