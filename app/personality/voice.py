from collections.abc import Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage

from app.common import FixedKind, Language


def rewrite(draft: str, sample: str, *, model: BaseChatModel | None = None) -> str:
    raise NotImplementedError


def repair(text: str, reason: str, evidence: Sequence[str], *, model: BaseChatModel | None = None) -> str:
    raise NotImplementedError


def smalltalk(message: str, dialogue: Sequence[BaseMessage], *, model: BaseChatModel | None = None) -> str:
    raise NotImplementedError


def language(sample: str, *, model: BaseChatModel | None = None) -> Language:
    raise NotImplementedError


def fixed(
    kind: FixedKind,
    sample: str,
    *,
    language: Language | None = None,
    model: BaseChatModel | None = None,
    **values: object,
) -> str:
    raise NotImplementedError
