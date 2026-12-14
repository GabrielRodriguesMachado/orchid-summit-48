import json
import math
import sys
from datetime import datetime
from pathlib import Path

from . import report
from .publish import FILES, omitted


def differences(expected, actual, path):
    if isinstance(expected, dict) and isinstance(actual, dict):
        for k in expected.keys() | actual.keys():
            if k not in expected or k not in actual:
                yield f"{path}.{k}"
            else:
                yield from differences(expected[k], actual[k], f"{path}.{k}")
    elif isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        for i, (a, b) in enumerate(zip(expected, actual)):
            yield from differences(a, b, f"{path}[{i}]")
    elif (
        isinstance(expected, (int, float))
        and isinstance(actual, (int, float))
        and not isinstance(expected, bool)
        and not isinstance(actual, bool)
    ):
        if not math.isclose(expected, actual, rel_tol=1e-9, abs_tol=1e-9):
            yield path
    elif type(expected) is not type(actual) or expected != actual:
        yield path


def markdown(text):
    tables = {}
    name = None
    for line in text.splitlines():
        if line.startswith("## "):
            name = line[3:]
            if name in tables:
                raise ValueError(f"duplicate table {name}")
            tables[name] = []
        elif line.startswith("|"):
            tables.setdefault(name, []).append([s.strip() for s in line.strip("|").split("|")])
    return tables


def compare_report(expected, actual):
    for i in (0, 1, 4):
        line = expected.splitlines()[i]
        if actual.splitlines()[i : i + 1] != [line]:
            yield line.split(":")[0]
    wanted = markdown(expected)
    found = markdown(actual)
    if list(wanted) != list(found):
        yield "table headings"
    for name, rows in found.items():
        if name in report.GATED and rows and rows[0][-1:] == ["Change"]:
            found[name] = [row[:-1] for row in rows]
    yield from differences(wanted, found, "tables")


def verify(path):
    bundle = path.with_suffix("")
    if not bundle.is_dir():
        raise ValueError(f"missing folder {bundle.name}")
    names = {p.stem for p in bundle.glob("round-*.json")}
    rounds = [f"round-{n + 1}" for n in range(len(names))]
    if names != set(rounds):
        raise ValueError(f"round files: {sorted(names.symmetric_difference(rounds))}")
    errors = []
    data = {}
    for name in (*FILES, *rounds):
        file = bundle / f"{name}.json"
        data[name] = json.loads(file.read_bytes())
        for row, key in omitted(name, data[name]):
            if key in row:
                errors.append(f"{file.name} contains {key}")
    for name in rounds:
        ids = set()
        for case in data[name]:
            key = (case["set"], case["id"])
            if key in ids:
                errors.append(f"{name} duplicate case {key}")
            ids.add(key)
    if not rounds and "Cases" in data["summary"]["lines"]:
        errors.append("missing round-1.json")
    run = data["run"]
    sections = report.tables([data[n] for n in rounds], data["conversations"], data["retrieval"], data["selftest"])
    result = report.summary(run, sections)
    errors.extend(differences(result, data["summary"], "summary.json"))
    errors.extend(compare_report(report.overview(run, sections, result), path.read_text()))
    return result, errors


def main(root=Path("evaluation/reports")):
    errors = []
    latest = None
    for path in sorted(root.glob("*.md")):
        try:
            result, changes = verify(path)
            errors.extend(f"{path.name}: {s}" for s in changes)
            if latest is None or datetime.fromisoformat(result["start"]) > datetime.fromisoformat(latest["start"]):
                latest = result
        except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
            errors.append(f"{path.name}: {exc}")
    if latest:
        try:
            errors.extend(differences(latest, json.loads((root / "latest.json").read_bytes()), "latest.json"))
        except (ValueError, OSError) as exc:
            errors.append(f"latest.json: {exc}")
    for error in errors:
        print(error)
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main(*map(Path, sys.argv[1:])))
