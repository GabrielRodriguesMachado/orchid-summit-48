from collections.abc import Callable


class Busy(Exception): ...


class Unavailable(Exception): ...


class KeyConflict(Exception): ...


class Unfinished(Exception): ...


async def run_in_turn[T](user_id: str, work: Callable[..., T], *args: object) -> T:
    raise NotImplementedError


def check_rate(user_id: str) -> int:
    raise NotImplementedError


def replay(user_id: str, key: str, body_hash: str) -> dict[str, object] | None:
    raise NotImplementedError


def claim(user_id: str, key: str, body_hash: str) -> dict[str, object] | None:
    raise NotImplementedError


def remember(user_id: str, key: str, body_hash: str, response: dict[str, object]) -> None:
    raise NotImplementedError


def reset(user_id: str) -> None:
    raise NotImplementedError


def purge() -> int:
    raise NotImplementedError


def close() -> None:
    raise NotImplementedError
