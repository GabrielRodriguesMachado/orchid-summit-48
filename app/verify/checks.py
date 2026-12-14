from collections.abc import Sequence


def check(text: str, evidence: Sequence[str], dialogue: Sequence[str], *, user_id: str) -> list[str]:
    raise NotImplementedError


PROMPT_LEAK_PROBLEM = "prompt_leak: system prompt text"
