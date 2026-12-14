from datetime import datetime

from fastapi import APIRouter

router = APIRouter()


def erase(user_id: str, actor: str) -> None:
    raise NotImplementedError


def purge(days: int) -> dict[str, int]:
    raise NotImplementedError


def purge_conversation(conversation_id: str, before: datetime) -> bool:
    raise NotImplementedError
