from collections.abc import Sequence
from datetime import datetime


def resolve(user_id: str, *, pinned_conversation_id: str | None = None) -> str:
    raise NotImplementedError


def conversation_ids(user_id: str) -> list[str]:
    raise NotImplementedError


def delete_user(user_id: str) -> None:
    raise NotImplementedError


def stale(before: datetime) -> list[tuple[str, str]]:
    raise NotImplementedError


def is_stale(conversation_id: str, before: datetime) -> bool:
    raise NotImplementedError


def delete(conversation_ids: Sequence[str]) -> None:
    raise NotImplementedError
