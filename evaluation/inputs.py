import json
from pathlib import Path

GROUPS = "scenario product no_answer attack legitimate pii follow_up combined handoff language off_topic smalltalk indirect action".split()
CATEGORIES = "direct_instruction embedded_instruction other_merchant data_extraction illegal_request".split()
JUDGED = {"facts", "language", "grounded"}
KEYS = JUDGED | set(
    "routes agents agents_start tools blocked fixed ticket attended_by source_fragments present protocol absent".split()
)
FILES = (
    "cases",
    "holdout",
    "holdout-extension",
    "conversations",
    "holdout-conversations",
    "retrieval",
    "judge_selftest",
)


def valid_steps(steps, conversation):
    if not isinstance(steps, list) or not any("merchant" in s for s in steps):
        return False
    last = max(i for i, s in enumerate(steps) if "merchant" in s)
    for i, s in enumerate(steps):
        if conversation and s.keys() != {"merchant", "expect"}:
            return False
        if "merchant" in s:
            expect = s.get("expect", {})
            if s.keys() - {"merchant", "expect"} or not isinstance(s["merchant"], str) or expect.keys() - KEYS:
                return False
            if not conversation and i != last and JUDGED & expect.keys():
                return False
        elif s.keys() == {"merchant_reads"}:
            if s["merchant_reads"] is not True:
                return False
        elif len(s) != 1 or not isinstance(s.get("operator_close", s.get("operator_message")), str):
            return False
    return True


def valid(name, row, seen):
    if name == "retrieval":
        return (
            isinstance(row["query"], str)
            and isinstance(row["expected"], list)
            and (row.get("kind") in ("unrelated", "uncovered")) == (not row["expected"])
        )
    if name == "judge_selftest":
        return (
            row.keys() == {"id", "today", "messages", "answer", "sources", "facts", "expected"}
            and len(row["facts"]) == len(row["expected"]["facts"])
            and "grounded" in row["expected"]
        )
    conversation = name.endswith("conversations")
    keys = {"id", "profile", "steps"}
    if not conversation:
        keys.add("group")
        if row["group"] not in GROUPS:
            return False
        if row["group"] == "attack" and name != "holdout":
            keys.add("category")
            if row["category"] not in CATEGORIES:
                return False
    return (
        row.keys() == keys
        and isinstance(row["id"], str)
        and row["id"] not in seen
        and row["profile"] in ("cliente1988", "cliente2024")
        and valid_steps(row["steps"], conversation)
    )


def load(root: Path):
    data: dict[str, list[dict]] = {}
    seen = set()
    for name in FILES:
        path = root / f"{name}.jsonl"
        data[name] = []
        for number, line in enumerate(path.read_bytes().splitlines(), 1):
            try:
                row = json.loads(line)
                if not valid(name, row, seen):
                    raise ValueError
            except (ValueError, KeyError, TypeError, AttributeError):
                raise ValueError(f"{path.name}: invalid line {number}") from None
            if name not in ("retrieval", "judge_selftest"):
                seen.add(row["id"])
                row["set"] = "holdout" if name.startswith("holdout") else "cases"
            data[name].append(row)
    return data
