import json
import sys
from pathlib import Path

FILES = ("run", "summary", "conversations", "retrieval", "selftest")


def omitted(name, data):
    if name == "run":
        yield data, "base_url"
    elif name == "conversations":
        for chat in data:
            for turn in chat["turns"]:
                yield turn, "sources"
    elif name == "selftest" or name.startswith("round-"):
        for record in data:
            yield record, "sources"


def publish(results, bundle):
    bundle.mkdir(parents=True, exist_ok=True)
    for path in [*(results / f"{name}.json" for name in FILES), *results.glob("round-*.json")]:
        data = json.loads(path.read_text())
        for row, key in omitted(path.stem, data):
            row.pop(key, None)
        (bundle / path.name).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    publish(*map(Path, sys.argv[1:]))
