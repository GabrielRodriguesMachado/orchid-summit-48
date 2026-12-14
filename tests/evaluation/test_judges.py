import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

from langchain_core.messages import AIMessage

from evaluation import judges, report, run


def record(**expect):
    return dict(messages=["hello"], answer="yes", sources=["text"], checks={}, expect=expect)


def reply(**extra):
    return AIMessage(
        content="~~~"
        + json.dumps({"grounded": True, "unsupported": [], "facts": [], "language": "en", **extra})
        + "~~~"
    )


def test_req_s17_15_judge_payload(fake, monkeypatch):
    monkeypatch.setattr(judges, "local_today", lambda: date(2026, 2, 1))
    pair = (fake.model, None)
    judges.judge(record(grounded=False), pair)
    assert not fake.model.calls
    judges.judge(record(grounded=False, language="en"), pair)
    judges.judge(fake.item, pair)
    first, second = fake.model.calls
    assert first[0].text == judges.JUDGE
    assert json.loads(first[1].text) == dict(
        messages=["hello"], sources=["text"], answer="yes", today="2026-02-01", facts=[]
    )
    assert json.loads(second[1].text)["today"] == fake.item["today"]


def test_req_s17_16_verdict_and_judge_error(scripted_model):
    good = reply(facts=[{"fact": "a", "present": True}])
    pair = (scripted_model([AIMessage(content="bad"), good, good, good]), None)
    for facts in ([], ["a", "b"], ["a"]):
        case = record(facts=facts, language="en")
        judges.judge(case, pair)
        assert case["judge_error"] == (len(facts) != 1)
    assert case["checks"] == dict(grounded=True, facts=True, language=True)
    case = record(facts=["a"], grounded=False)
    judges.judge(case, pair)
    assert case["checks"] == {"facts": True}
    case = record()
    judges.judge(case, pair)
    assert case["judge_error"] and case["verdict"] is None


def test_req_s17_17_second_judge(monkeypatch, scripted_model):
    first = Mock(return_value=scripted_model([reply()] * 3))
    second = Mock(return_value=scripted_model([reply(grounded=False), AIMessage(content="bad")]))
    monkeypatch.setattr(judges, "ChatOpenAI", first)
    monkeypatch.setattr(judges, "ChatAnthropic", second)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert judges.models()[1] is None
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    assert judges.models()[1] is None
    second.assert_not_called()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    pair = judges.models()
    assert first.call_args.kwargs["timeout"] == second.call_args.kwargs["timeout"] == 120
    case = record()
    judges.judge(case, pair)
    assert case["checks"]["grounded"] and not case["second"]["grounded"]
    assert pair[0].calls == pair[1].calls
    case = record()
    judges.judge(case, pair)
    assert case["second_error"]
    judges.judge(record(grounded=False, language="en"), pair)
    assert len(pair[1].calls) == 2


def test_req_s17_18_selftest_agreement(fake, monkeypatch, scripted_model):
    fake.write(
        "judge_selftest",
        *(dict(fake.item, id=i, facts=["a"], expected=dict(grounded=True, facts=[True])) for i in range(3)),
    )
    first = scripted_model([reply(facts=[dict(fact="a", present=v)]) for v in (True, False, True)])
    second = scripted_model([reply(grounded=v) for v in (False, True, True)])
    monkeypatch.setattr(judges, "models", lambda: (first, second))
    assert run.main(["--selftest", "--judge-workers", "1"]) == 1
    assert [(i["id"], i["agree"]) for i in fake.read("selftest")] == [(0, True), (1, False), (2, True)]
    assert len(first.calls) == len(second.calls) == 3
    assert (fake.out / "summary.md").read_text().count("2 of 3") == 2
    fake.write("judge_selftest", *([fake.item] * 46))
    monkeypatch.setattr(judges, "models", lambda: (scripted_model([reply()]), None))
    assert run.main(["--selftest"]) == 1
    assert "1 of 46" in (fake.out / "summary.md").read_text()


def test_req_s17_19_retrieval_lines(fake):
    run.search.side_effect = lambda q: SimpleNamespace(chunks=[SimpleNamespace(url="page")] if q == "hit" else [])
    rows = [
        run.retrieve(dict(query=q, expected=["pag"], **kind))
        for kind, queries in [({}, ["hit"] * 3 + ["miss"]), ({"kind": "keyword"}, ["hit", "miss"])]
        for q in queries
    ]
    rows.extend(
        run.retrieve(dict(query=q, expected=[], kind=k)) for q, k in [("hit", "unrelated"), ("miss", "uncovered")]
    )
    assert run.search.call_count == 8
    assert [line.values for line in report.once([], rows, [])] == [[75], [50], [0], [100]]
