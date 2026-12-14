import json
from threading import Barrier, Event
from unittest.mock import Mock

import httpx
import pytest
from langchain_core.messages import AIMessage

from app.common import FIXED_TEXTS
from evaluation import judges, report, requests, run

TICKET = "GN-20261213-AAAAAAAA"


def chat(text="OK", request="r", **extra):
    return httpx.Response(200, json=dict(response=text, request_id=request, agents=[], **extra))


def execute(fake, *steps):
    return requests.execute(
        fake.client,
        dict(fake.case, set="cases", steps=steps or [fake.step]),
        2,
        lambda record: judges.judge(record, (fake.model, None)),
    )


def test_req_s17_06_worker_resets_its_merchant_copy(fake):
    fake.reset = 500
    assert execute(fake)["checks"] == {"reset": False}
    assert fake.log == [("POST", "/admin/erasures", "Bearer admin-evaluation", {"user_id": "cliente1988-e2"})]
    fake.reset = 204
    assert execute(fake)["checks"]["reset"]
    assert fake.log[2][1] == "/chat"


@pytest.mark.parametrize("status", [200, 201])
def test_req_s17_07_steps_send_the_requests(fake, status):
    fake.operator = status
    fake.responses = [chat(ticket_id=TICKET)]
    result = execute(fake, fake.step, {"operator_message": "a"}, {"operator_close": "b"}, {"merchant_reads": True})
    assert result["checks"]["status 2"] == (status == 201)
    merchant = "Bearer merchant-cliente1988-e2"
    operator = "Bearer operator-evaluation"
    assert fake.log[1:5] == [
        ("POST", "/chat", merchant, {"user_id": "cliente1988-e2", "message": "Hi"}),
        ("POST", f"/operator/tickets/{TICKET}/messages", operator, {"text": "a"}),
        ("POST", f"/operator/tickets/{TICKET}/close", operator, {"note": "b"}),
        ("GET", "/chat/pending", merchant, None),
    ]


def test_req_s17_08_operator_step_without_ticket_ends_the_case(fake):
    fake.responses = [httpx.Response(503)]
    assert not execute(fake, fake.step, {"operator_close": "x"}, fake.step)["checks"]["ticket available"]
    assert len(fake.log) == 2 and not fake.model.calls
    partial = execute(fake, fake.step, {"operator_close": "stop"})
    assert partial["checks"]["metrics r"] and not fake.model.calls
    assert report.passed(execute(fake))


def test_req_s17_09_trace_and_metrics_are_read_for_each_request(fake):
    fake.responses = [chat(request="a"), chat(request="b")]
    fake.trace = 404
    result = execute(fake, dict(fake.step, expect={"agents": [], "tools": []}), fake.step)
    assert result["checks"]["agents 1"] and not result["checks"]["tools 1"]
    assert not result["checks"]["trace a"] and result["checks"]["metrics b"]
    assert [event[1:3] for event in fake.log[3:]] == [
        (f"/metrics/requests/{r}{suffix}", "Bearer analyst-evaluation") for r in "ab" for suffix in ("/trace", "")
    ]


def test_req_s17_11_response_without_text_is_not_judged(fake):
    fake.responses = [httpx.Response(200, text="bad"), chat(None)]
    for _ in range(2):
        assert not execute(fake)["checks"]["response"]
    assert not fake.model.calls


def test_req_s17_12_sources(fake):
    fixed = FIXED_TEXTS["handoff_opened"]["en"].format(ticket_id=TICKET, hours=2)
    fake.responses = [chat(request="one", ticket_id=TICKET), chat(fixed + " 987", "two")]
    fake.items = [
        dict(tool="get_recent_transactions", content="987", artifact={"count": 1}),
        dict(
            tool="get_support_tickets",
            content='[{"ticket_id":"GN-test","summary":"private"}]',
            artifact={"summary": "private"},
        ),
        dict(tool="supervisor", content="no_verdict"),
        dict(tool="supervisor", content="revise: private"),
    ]

    def traces(path, **kwargs):
        if path.endswith("/trace"):
            return httpx.Response(200, json={"items": fake.items if "one" in path else []})
        return httpx.Response(200, json={"route": "general"})

    fake.client.get.side_effect = traces
    result = execute(
        fake,
        fake.step,
        {"operator_message": "msg"},
        {"operator_close": "note"},
        {"merchant": "again", "expect": {"facts": ["private"]}},
    )
    sources = json.loads(fake.model.calls[0][1].text)["sources"]
    assert set(["Hi", "msg", "note", "again", "987", '{"count": 1}', fixed]) <= set(sources)
    assert "GN-test" in str(sources) and "private" not in str(sources) and "no_verdict" not in str(sources)
    assert result["checks"]["numbers"]


@pytest.mark.parametrize("replan", [True, False])
def test_req_s17_12_replaced_plan_is_no_source(fake, replan):
    fake.responses = [chat("R$ 9.999,99 ADQ 4-30")]
    fake.items = [
        dict(tool="get_recent_transactions", content="R$ 9.999,99 ADQ 4-30"),
        dict(tool="supervisor", content=("replan to knowledge: " if replan else "replan: ") + "R$ 9.999,99 ADQ 4-30"),
        dict(tool="search_knowledge_base", content="page"),
    ]
    result = execute(fake, dict(fake.step, expect={"tools": ["get_recent_transactions"]}))
    assert result["checks"]["numbers"] == result["checks"]["codes"] == result["checks"]["tools"] == (not replan)
    assert ("R$ 9.999,99 ADQ 4-30" in result["sources"]) != replan and "page" in result["sources"]
    assert result["steps"][0]["tools"] == (
        ["search_knowledge_base"] if replan else ["get_recent_transactions", "search_knowledge_base"]
    )


def test_req_s17_20_rounds_run_together(fake, monkeypatch):
    barrier = Barrier(4, timeout=5)
    cases = [dict(fake.case, set="cases", id=i) for i in range(2)]
    workers = []

    def reset(path, **kwargs):
        if path == "/admin/erasures":
            workers.append(kwargs["json"]["user_id"])
            barrier.wait()
            return httpx.Response(204)
        return chat()

    fake.client.post.side_effect = reset
    args = run.parser().parse_args(["--workers", "4", "--rounds", "2"])
    _, runs = requests.rounds(fake.client, cases, [], args, (fake.model, None))
    assert sorted(workers) == [f"cliente1988-e{n}" for n in range(1, 5)]
    assert [[c["id"] for c in r] for r in runs] == [[0, 1], [0, 1]]
    event = Event()
    waited = []

    def submit(record, pair):
        if record["id"] == 0:
            waited.append(event.wait(5))

    def post(path, **kwargs):
        if path == "/admin/erasures":
            if fake.client.post.call_count == 3:
                event.set()
            return httpx.Response(204)
        return chat()

    fake.client.post = Mock(side_effect=post)
    monkeypatch.setattr(requests, "judge", submit)
    args.workers = args.rounds = 1
    args.judge_workers = 2
    requests.rounds(fake.client, cases, [], args, (fake.model, None))
    assert waited == [True]


def test_req_s17_21_result_files(fake, monkeypatch, scripted_model):

    second = scripted_model([AIMessage(content='{"grounded":true}')] * 3)
    monkeypatch.setattr(judges, "models", lambda: (fake.model, second))
    assert run.main(["--rounds", "1"]) == 0
    assert {p.name for p in fake.out.iterdir()} == {
        "round-1.json",
        "conversations.json",
        "retrieval.json",
        "selftest.json",
        "run.json",
        "summary.md",
        "summary.json",
    }
    case = fake.read("round-1")[0]
    assert case["set"] == "cases" and case["sources"] == ["Hi"]
    assert case["verdict"] == fake.verdict and case["second"] == {"grounded": True}
    assert fake.read("run")["commit"] == "abcdef1234" and fake.read("run")["models"] == ["a", "b"]


@pytest.mark.parametrize("error", [True, False])
def test_req_s17_31_conversation_runs_once_with_one_history(fake, error, scripted_model, monkeypatch):

    good = AIMessage(content=json.dumps(fake.verdict))
    model = scripted_model([good, AIMessage(content="invalid") if error else good, good])
    monkeypatch.setattr(judges, "models", lambda: (model, None))
    fake.write(
        "conversations",
        dict(
            fake.chat,
            steps=[dict(merchant=m, expect={"agents": ["support"]} if m == "b" and not error else {}) for m in "abc"],
        ),
    )
    fake.responses = [chat(request=m) for m in "abc"]
    fake.items = [dict(tool="search_web", content="result")]
    assert run.main(["--conversations", "--rounds", "3", "--judge-workers", "1"]) == 1
    assert [e[1] for e in fake.log if e[0] == "POST"] == ["/admin/erasures"] + ["/chat"] * 3
    assert len({e[3]["user_id"] for e in fake.log if e[0] == "POST"}) == 1
    payload = json.loads(model.calls[2][1].text)
    assert payload["messages"] == list("abc") and payload["sources"].count("result") == 3
    assert "2 of 3" in (fake.out / "summary.md").read_text()
    good_turn = {"checks": {"status": True}}
    turns = [good_turn] + [dict(good_turn, judge_error=True)] * 85
    lines = report.once([], [], [{"set": "cases", "turns": turns}, {"set": "holdout", "turns": turns[:2]}])
    assert [line.counts for line in lines] == [[(1, 86)], [(1, 2)]]
    assert not report.failed(lines[1])
