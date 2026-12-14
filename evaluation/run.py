import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.rag import search

from . import judges, report
from .inputs import load
from .requests import rounds

ROOT = Path("evaluation")


def positive(value):
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return n


def parser():
    p = argparse.ArgumentParser()
    p.add_argument("--base-url", default=os.getenv("APP_URL") or "http://localhost:8000")
    p.add_argument("--rounds", type=positive, default=3)
    p.add_argument("--workers", type=int, choices=range(1, 25), default=24)
    p.add_argument("--judge-workers", type=positive, default=24)
    p.add_argument("--out", type=Path, default=ROOT / "results")
    p.add_argument("--previous", type=Path, default=ROOT / "reports/latest.json")
    p.add_argument("--set", choices=["cases", "holdout"])
    p.add_argument("--group")
    p.add_argument("--case")
    mode = p.add_mutually_exclusive_group()
    for key in ("selftest", "retrieval", "conversations"):
        mode.add_argument("--" + key, action="store_true")
    return p


def retrieve(row):
    urls = [c.url for c in search(row["query"]).chunks]
    expected = row["expected"]
    correct = any(f in u for f in expected for u in urls) if expected else not urls
    return {"kind": "question", **row, "urls": urls, "correct": correct}


def select(args):
    data = load(ROOT)
    filters = {key: v for key, v in (("set", args.set), ("id", args.case), ("group", args.group)) if v is not None}
    cases = data["cases"] + data["holdout"] + data["holdout-extension"]
    if filters:
        selected = [c for c in cases if filters.items() <= c.items()]
        if not selected:
            raise ValueError("No matching case")
        return selected, [], [], []
    full = not (args.selftest or args.retrieval or args.conversations)
    return (
        cases if full else [],
        data["conversations"] + data["holdout-conversations"] if full or args.conversations else [],
        data["retrieval"] if full or args.retrieval else [],
        data["judge_selftest"] if full or args.selftest else [],
    )


def save(args, run, runs, conversations, retrieval, selftest):
    rows = [s for c in conversations for s in c["turns"]] + [s for r in runs for c in r for s in c["steps"]]
    run["models"] = sorted(
        {model for s in rows for step in s.get("metrics", {}).get("steps", {}).values() for model in step["models"]}
    )
    sections = report.tables(runs, conversations, retrieval, selftest)
    result = report.summary(run, sections)
    previous = json.loads(args.previous.read_text()) if args.previous.exists() else None
    overview = report.overview(run, sections, result, previous)
    details = report.details(runs, conversations, selftest, run["judges"][1] == judges.SECOND)
    args.out.mkdir(parents=True, exist_ok=True)
    files = dict(run=run, conversations=conversations, retrieval=retrieval, selftest=selftest, summary=result)
    files.update({f"round-{n}": r for n, r in enumerate(runs, 1)})
    for name, value in files.items():
        (args.out / f"{name}.json").write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    (args.out / "summary.md").write_text(overview + "\n\n" + details + "\n")
    print(overview)
    return 0 if result["gate"]["passed"] else 1


def main(argv=None):
    args = parser().parse_args(argv)
    with httpx.Client(base_url=args.base_url, timeout=120) as client:
        try:
            cases, conversations, queries, selftest = select(args)
            if cases or conversations:
                if not os.getenv("AUTH_PRIVATE_KEY"):
                    raise ValueError("Missing AUTH_PRIVATE_KEY")
                if client.get("/health").status_code != 200:
                    raise ValueError("GET /health failed")
        except (OSError, ValueError, httpx.HTTPError) as exc:
            print(exc, file=sys.stderr)
            return 2
        run: dict = dict(
            start=datetime.now(UTC).isoformat(),
            commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
            base_url=args.base_url,
        )
        pair = judges.models() if cases or conversations or selftest else (None, None)
        run["judges"] = [judges.FIRST, judges.SECOND if pair[1] else "no second judge"]
        with ThreadPoolExecutor(args.judge_workers) as pool:
            list(pool.map(lambda item: judges.judge(item, pair), selftest))
        with ThreadPoolExecutor(args.workers) as pool:
            retrieval = list(pool.map(retrieve, queries))
        chats, runs = rounds(client, cases, conversations, args, pair)
    return save(args, run, runs, chats, retrieval, selftest)


if __name__ == "__main__":
    sys.exit(main())
