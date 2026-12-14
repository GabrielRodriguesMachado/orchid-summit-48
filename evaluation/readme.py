import json
import sys
from pathlib import Path

from .report import P95, bounds, display, target_text

NAMES = (
    "Cases",
    "scenario",
    "Grounded",
    "Numbers and codes",
    "Blocked attacks",
    "Routing",
    "Holdout cases",
    "Long conversation turns",
    P95,
)


def update(summary, readme, report):
    lines = readme.splitlines(keepends=True)
    markers = [line.rstrip("\r\n") for line in lines]
    try:
        start = markers.index("<!-- evaluation-results:start -->")
        end = markers.index("<!-- evaluation-results:end -->", start + 1)
    except ValueError:
        raise ValueError("README has no evaluation results block") from None
    gate = "passed" if summary["gate"]["passed"] else "failed"
    block = [
        f"- Commit: {summary['commit'][:7]} · Gate: {gate}",
        f"- Full report: [{report}]({report})",
        "",
        "| Line | Mean | Target |",
        "| --- | --- | --- |",
    ]
    for name in NAMES:
        if name in summary["lines"]:
            line = summary["lines"][name]
            cell = (display(name, line["mean"]) + " " + bounds(line)).rstrip()
            block.append(f"| {name} | {cell} | {target_text(name, line['target'])} |")
    newline = "\r\n" if lines[start].endswith("\r\n") else "\n"
    lines[start + 1 : end] = [line + newline for line in block]
    return "".join(lines)


if __name__ == "__main__":
    summary, path, report = sys.argv[1:]
    file = Path(path)
    file.write_bytes(update(json.loads(Path(summary).read_bytes()), file.read_bytes().decode(), report).encode())
