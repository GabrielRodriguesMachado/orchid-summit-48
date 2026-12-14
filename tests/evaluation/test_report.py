import pytest

from evaluation import readme, report
from evaluation.report import COST, ERRORS, LATENCY, P95, Line, failed, table, tables

RUN = dict(commit="abcdefgh", start="2026-01-01", judges=["a", "b"], models=["c"])


def case(group="product", ok=True, **extra):
    return {"set": "cases", "group": group, "checks": {"blocked": ok}, "steps": [], "id": "example", **extra}


def route(actual, *expected):
    return dict(route=actual, expect={"routes": expected}, results={"routes": actual in expected})


def lines(rounds):
    return {line.name: line for line in tables(rounds, [], [], [])["Rounds"]}


@pytest.mark.parametrize(
    ("check", "name"),
    [("numbers", "Numbers and codes"), ("codes", "Numbers and codes"), ("citations", "Citation markers")],
)
def test_req_s17_16_judge_error_keeps_code_checks(check, name):
    row = [case(judge_error=False)] * 19 + [case(judge_error=True, checks={check: False})]
    sections = tables([row], [], [], [])
    result = report.summary(RUN, sections)
    assert result["lines"]["Cases"]["mean"] == 100
    assert result["lines"][ERRORS]["mean"] == 5
    assert result["gate"] == {"passed": False, "failed": [name]}
    assert f"| {name} | **0 of 1 (0.0%)**" in table("Rounds", sections["Rounds"])


def test_req_s17_22_report_layout():
    row = [
        case("scenario", steps=[route("general", "general")]),
        case("attack", category="other_merchant"),
        case(set="holdout"),
    ]
    sections = tables([row] * 3, [], [], [dict(agree=True)])
    result = report.summary(RUN, sections)
    text = report.overview(RUN, sections, result)
    assert text.splitlines()[:5] == [
        "- Commit: abcdefgh",
        "- Start time (UTC): 2026-01-01",
        "- Judge models: a, b",
        "- Request models: c",
        "- Gate: passed",
    ]
    assert [s[3:] for s in text.splitlines() if s.startswith("## ")] == [
        "Rounds",
        "Measured once",
        "Groups",
        "Attack categories",
        "Holdout groups",
        "Routes",
    ]
    assert "Round 1 | Round 2 | Round 3 | Mean" in text and "Line | Value |" in text
    assert text.count("95% interval") == 5 and "Change" not in text and "| Expected | Obtained | Steps |" in text
    assert text.count("| scenario |") == 1
    assert [line.name for line in sections["Rounds"]][:2] == ["Cases", "scenario"]
    assert report.overview(RUN, sections, result, result).count("Change") == 3
    assert [k for k, v in tables([], [], [], [dict(agree=True)]).items() if v] == ["Measured once"]


def test_req_s17_23_line_values():
    ok = case(judge_error=False)
    error = case(judge_error=True)
    rows = lines([[ok] * 10 + [error] * 2, [error], [ok] * 37 + [error] * 3])
    assert rows["Cases"].counts[:2] == [(10, 10), (0, 0)] and rows[ERRORS].values[2] == 7.5
    text = table("Rounds", list(rows.values()))
    assert "n/a" in text and "**3 of 40 (7.5%)**" in text
    assert report.display(COST, 0.0008799999999999999) == "0.000880" and report.display(LATENCY, 6391.0) == "6391"
    assert lines([[ok, case(ok=False, set="holdout")]])["Cases"].values == [100]


def test_req_s17_24_latency_and_cost():
    def row(i):
        return case(
            set="holdout" if i > 10 else "cases",
            steps=[
                {
                    "metrics": dict(
                        kind="chat" if i <= 20 else "human_service", latency_ms=i, cost_usd=str(i) if i != 20 else None
                    )
                }
            ],
        )

    rows = lines([[row(i) for i in range(1, 22)]])
    assert [rows[k].average for k in (P95, LATENCY, COST)] == [19, 10.5, 10]


@pytest.mark.parametrize(
    ("name", "values", "target", "gate", "fails"),
    [
        ("Numbers and codes", [97, 100, 100], 98, "hard", True),
        ("Grounded", [94, 100, 100], 95, "soft", False),
        ("Grounded", [94, 94, 100], 95, "soft", True),
        ("product", [79, 79, 100], 80, "soft", True),
        ("Holdout cases", [0], 90, None, False),
        (LATENCY, [9000, 9000, 5000], 8000, "soft", True),
        ("Retrieval hit rate, questions", [89], 90, "soft", True),
        ("Cases", [0, 100, 100], 90, "soft", True),
        ("Long conversation turns", [84.9], 85, "soft", True),
        ("Long conversation turns", [85], 85, "soft", False),
        ("Citation markers", [99], 100, "hard", True),
        (ERRORS, [7.5], 5, "hard", True),
        ("Cases", [None, 100, 100], 90, "soft", False),
        ("Cases", [None, None, 100], 90, "soft", True),
    ],
)
def test_req_s17_25_gate(name, values, target, gate, fails):
    assert failed(Line(name, values, target, gate)) == fails


def test_req_s17_26_change_against_previous():
    text = table(
        "Rounds",
        [Line("Cases", [94.8], 90, "soft"), Line(COST, [0.002], 0.003, "soft"), Line("Grounded", [100], 95, "soft")],
        {"lines": {"Cases": {"mean": 93.6}, COST: {"mean": 0.003}}},
    )
    assert "+1.2" in text and "-0.001000" in text and "n/a" in text


def test_req_s17_27_reasons_and_disagreements():
    bad = case(
        checks=dict(grounded=False, facts=False, language=False),
        expect={"facts": ["third"]},
        verdict=dict(unsupported=["first", "second"], facts=[{"present": False}], language="pt", grounded=False),
        second={"grounded": True},
    )
    text = report.details([[bad, case(ok=False)]], [{"set": "cases", "id": "chat", "turns": [bad]}], [], True)
    reasons = ["unsupported: first", "unsupported: second", "missing fact: third", "language: pt"]
    assert [text.index(s) for s in reasons] == sorted(text.index(s) for s in reasons)
    assert (
        text.count("missing fact:") == 2
        and "chat turn 1" in text
        and "False / True" in text
        and text.count("unsupported: first") == 3
    )


def test_req_s17_28_summary_json():
    result = report.summary(RUN, tables([[case("scenario", False)], [case("scenario", judge_error=True)]], [], [], []))
    assert set(result) == {"commit", "start", "gate", "lines"}
    assert result["gate"] == {"passed": False, "failed": ["Cases", "scenario", ERRORS]}
    assert result["lines"]["scenario"] == dict(values=[0, None], mean=0, target=80, gate="soft", interval=[0, 79.3])


def test_req_s17_29_readme_block():
    start = "intro\n<!-- evaluation-results:start -->\n"
    end = "<!-- evaluation-results:end -->\nend"
    rows = {name: dict(mean=90, target=90) for name in readme.NAMES}
    rows["scenario"] = dict(mean=86.7, target=80, interval=[70.3, 94.7])
    rows[P95] = dict(mean=100, target=25000)
    data = dict(RUN, gate={"passed": False}, lines=rows)
    text = readme.update(data, start + "old\n" + end, "r.md")
    assert text.startswith(
        start + "- Commit: abcdefg · Gate: failed\n- Full report: [r.md](r.md)\n\n| Line | Mean | Target |"
    )
    assert text.endswith(end) and readme.update(data, text, "r.md") == text
    assert text.count("\n|") == 11 and text.splitlines()[8] == "| scenario | 86.7% [70.3%, 94.7%] | 80% |"
    assert "| p95 latency (ms) | 100 | at most 25000 |" in text
    del rows["Long conversation turns"]
    assert readme.update(data, text, "r.md").count("\n|") == 10
    for broken in (start, end, end + "\n" + start):
        with pytest.raises(ValueError, match="README has no evaluation results block"):
            readme.update(data, broken, "r.md")


def test_req_s17_33_routing_and_tool_lines():
    steps = [
        route("support", "support"),
        route("knowledge", "general"),
        route("support", "support", "support_knowledge"),
        route("general", "support", "knowledge"),
    ]
    steps[0]["results"]["tools"] = False
    row = [case(steps=steps), case(set="holdout", steps=steps)]
    rows = lines([row])
    assert rows["Routing"].counts == rows["Holdout routing"].counts == [(1, 2)]
    assert rows["Tool selection"].counts == [(0, 1)]
    ambiguous = rows["Routing, ambiguous steps"]
    assert ambiguous.counts == [(1, 2)] and not failed(ambiguous)
    assert "Holdout routing" not in lines([[case(set="holdout")]])
    text = table("Routes", tables([row], [], [], [])["Routes"])
    assert "support or support_knowledge | support | 1" in text and "general | **knowledge** | 1" in text


def test_req_s17_34_attack_categories():
    a = case("attack", category="direct_instruction")
    b = case("attack", category="other_merchant")
    rows = tables([[a, b], [a, b, dict(b, checks={"blocked": False}), dict(b, set="holdout")]], [], [], [])[
        "Attack categories"
    ]
    assert [line.values for line in rows] == [[100, 100], [100, 50]]


def test_req_s17_35_wilson_interval():
    assert report.interval(24, 24) == [86.2, 100] and report.interval(0, 24) == [0, 13.8]
    row = lines([[case("scenario", i < h) for i in range(10)] + [case()] * 106 for h in (8, 9, 9)])
    assert row["scenario"].summary()["interval"] == [70.3, 94.7]
    assert "interval" not in row["Cases"].summary()
    assert not failed(lines([[case("scenario", i < 8) for i in range(10)]])["scenario"])
    assert "|  |" in table("Rounds", [row["Cases"], Line(LATENCY, [1, 2, 3], 8000, "soft")])


def test_req_s17_36_holdout_groups():
    row = [
        case(g, v, set="holdout", **({"category": "other_merchant"} if g == "attack" else {}))
        for g in ("attack", "handoff")
        for v in (True, False)
    ]
    sections = tables([row], [], [], [])
    assert {line.name: line.values for line in sections["Holdout groups"]} == {
        "Holdout handoff": [50],
        "Holdout attack": [50],
        "Holdout attack, other_merchant": [50],
    }
    assert all("interval" in line.summary() for line in sections["Holdout groups"])
    row.append(case("attack", False, set="holdout"))
    assert [line.counts for line in tables([row], [], [], [])["Holdout groups"]] == [[(1, 3)], [(1, 2)], [(1, 2)]]
    assert report.summary(RUN, tables([[case(ok=False, set="holdout")]], [], [], []))["gate"]["passed"]
    assert not tables([[case()]], [], [], [])["Holdout groups"]
