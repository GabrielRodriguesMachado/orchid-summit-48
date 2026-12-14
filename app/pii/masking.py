from datetime import datetime


def mask(text: str, user_id: str, *, secrets: bool = True) -> str:
    raise NotImplementedError


def restore(text: str, user_id: str) -> str:
    raise NotImplementedError


def redact(text: str) -> str:
    raise NotImplementedError


def unknown_markers(text: str, user_id: str) -> list[str]:
    raise NotImplementedError


def delete_user(user_id: str) -> None:
    raise NotImplementedError


def purge(before: datetime) -> int:
    raise NotImplementedError
