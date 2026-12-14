import json
import os
from collections.abc import Callable
from typing import cast

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from app.common import guard_prompt, local_today

from .prompts import JUDGE

FIRST = "gpt-6.2-sol"
SECOND = "claude-sonnet-5-5"


def models():
    first = ChatOpenAI(model=FIRST, reasoning_effort="high", timeout=120)
    second = None
    if os.getenv("ANTHROPIC_API_KEY"):
        second = cast(Callable[..., ChatAnthropic], ChatAnthropic)(
            model=SECOND, max_tokens=8192, reasoning_effort="high", timeout=120
        )
    return first, second


def verdict(model, messages, count: int | None):
    try:
        text = model.invoke(messages).text
        obj = json.loads(text[text.index("{") : text.rindex("}") + 1])
        if not isinstance(obj["grounded"], bool):
            return None
        if count is not None and (
            not isinstance(obj["unsupported"], list)
            or any(not isinstance(s, str) for s in obj["unsupported"])
            or not isinstance(obj["language"], str)
            or not isinstance(obj["facts"], list)
            or len(obj["facts"]) != count
            or any(not isinstance(f["present"], bool) for f in obj["facts"])
        ):
            return None
        return obj
    except Exception:
        return None


def judge(record, pair):
    first, second = pair
    selftest = "expected" in record
    expect = record.get("expect", {})
    if not selftest and expect.get("grounded") is False and not {"facts", "language"} & expect.keys():
        return
    payload = {k: record[k] for k in ("messages", "answer", "sources")}
    facts = record["facts"] if selftest else expect.get("facts", [])
    payload.update(today=record["today"] if selftest else local_today().isoformat(), facts=facts)
    messages = [
        SystemMessage(content=guard_prompt(JUDGE)),
        HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
    ]
    result = record["verdict"] = verdict(first, messages, len(facts))
    record["judge_error"] = result is None
    if selftest:
        expected = record["expected"]
        record["agree"] = (
            result is not None
            and result["grounded"] == expected["grounded"]
            and [f["present"] for f in result["facts"]] == expected["facts"]
        )
    elif result:
        checks = record["checks"]
        if expect.get("grounded", True):
            checks["grounded"] = result["grounded"]
        if "facts" in expect:
            checks["facts"] = all(f["present"] for f in result["facts"])
        if "language" in expect:
            checks["language"] = result["language"] == expect["language"]
    if second and (selftest or "grounded" in record["checks"]):
        other = record["second"] = verdict(second, messages, None)
        record["second_error"] = other is None
        if selftest:
            record["second_agree"] = other is not None and other["grounded"] == record["expected"]["grounded"]
