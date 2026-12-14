import json
import os
import subprocess
import sys
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from itertools import product
from typing import TypedDict, get_args
from unittest.mock import Mock
from uuid import uuid4

import pytest
from langchain.agents import create_agent
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.graph import START, StateGraph
from prometheus_client import REGISTRY, CollectorRegistry, generate_latest
from psycopg import sql

from app import metrics
from app.common import MetricsEvent, MetricsKind, Outcome, Route, connection
from app.metrics import collector, storage


@pytest.fixture
def conversation_id(unique_user_id):
    key = str(uuid4())
    with connection() as conn:
        conn.execute("INSERT INTO conversations VALUES (%s,%s,now(),now())", (key, unique_user_id))
    try:
        yield key
    finally:
        with connection() as conn:
            conn.execute("DELETE FROM conversations WHERE conversation_id = %s", (key,))


def save(conversation_id, usage, latency=100, kind: MetricsKind = "chat", outcome: Outcome = "ok"):
    key = str(uuid4())
    metrics.save(key, conversation_id, kind, usage, latency, outcome=outcome)
    return metrics.request(key)


def message():
    return AIMessage(
        "answer",
        response_metadata={"model_name": "gpt-6-luna", "model": "ignored"},
        usage_metadata={"input_tokens": 10, "output_tokens": 4, "total_tokens": 14},
    )


def test_req_s14_01_calls_inside_collect_are_recorded(scripted_model):
    model = scripted_model([message() for _ in range(5)])
    model.invoke("before")
    with metrics.collect("api") as usage:
        model.invoke("inside")
    model.invoke("after")
    with pytest.raises(ValueError), metrics.collect("api") as failed:
        model.invoke("inside")
        raise ValueError
    model.invoke("after")
    for result in (usage, failed):
        assert list(result.calls) == ["api"]
        assert len(result.calls["api"]) == 1
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    subprocess.run([sys.executable, "-c", "import app.metrics"], env=env, check=True)


class State(TypedDict):
    count: int


@pytest.fixture
def support_graph(scripted_model, monkeypatch):
    clock = Mock(return_value=0)
    monkeypatch.setattr(collector, "perf_counter", clock)

    @tool
    def lookup() -> str:
        """Look up the account."""
        clock.return_value += 1
        return "done"

    first = message()
    first.tool_calls = [{"name": "lookup", "args": {}, "id": "one", "type": "tool_call"}]
    agent = create_agent(scripted_model([first, message(), first, message()]), tools=[lookup])
    voice = scripted_model([AIMessage("answer", response_metadata={"model": "claude-haiku-5-5"})])

    def support(state):
        agent.invoke({"messages": [("user", "question")]})
        if state["count"]:
            clock.return_value += 1
            raise ValueError("failed")
        return {"count": 1}

    def personality(state):
        clock.return_value += 0.5
        voice.invoke("question")
        return state

    graph = StateGraph(State)
    graph.add_sequence([support, personality])
    return graph, clock


def test_req_s14_02_step_comes_from_graph_node(support_graph, conversation_id):
    graph, _ = support_graph
    graph.add_edge(START, "support")
    with metrics.collect("api") as usage:
        graph.compile().invoke({"count": 0})
    steps = save(conversation_id, usage)["steps"]
    assert set(steps) == {"support", "personality"}
    assert steps["support"] == dict(
        latency_ms=1000,
        model_calls=2,
        input_tokens=20,
        output_tokens=8,
        cost_usd=0.000006,
        models=["gpt-6-luna"],
    )
    assert steps["personality"] == dict(
        latency_ms=500,
        model_calls=1,
        input_tokens=0,
        output_tokens=0,
        cost_usd=0,
        models=["claude-haiku-5-5"],
    )


def test_req_s14_02_fallback_chat_call_counts_once(scripted_model):
    def route(state):
        scripted_model([message()]).invoke("question")
        return state

    graph = StateGraph(State)
    graph.add_node(route)
    graph.add_edge(START, "route")
    with metrics.collect("api") as usage:
        graph.compile().invoke({"count": 0})
    (call,) = usage.calls["route"]
    assert (call.input_tokens, call.output_tokens) == (10, 4)


def test_req_s14_03_step_latency_from_node_runs(support_graph, conversation_id):
    graph, clock = support_graph

    def prepare(state):
        clock.return_value += 0.25
        return state

    graph.add_node(prepare)
    graph.add_edge("prepare", "support")
    graph.add_edge(START, "prepare")
    graph.add_edge("personality", "support")
    with metrics.collect("api") as usage:
        metrics.add_model_usage("route", "gpt-6-luna", 10, 5, 300)
        with pytest.raises(ValueError, match="failed"):
            graph.compile().invoke({"count": 0})
    steps = save(conversation_id, usage, outcome="error")["steps"]
    assert steps["prepare"] == dict(
        latency_ms=250, model_calls=0, input_tokens=0, output_tokens=0, cost_usd=0, models=[]
    )
    assert set(steps) == {"prepare", "support", "personality", "route"}
    assert steps["support"]["latency_ms"] == 3000
    assert steps["route"]["latency_ms"] == 300


def test_req_s14_04_helpers_without_collect_do_nothing():
    with metrics.collect("api") as usage:
        metrics.add_event("refused")
        metrics.add_event("refused")
        metrics.set_route("blocked")
        metrics.set_route("general")
    metrics.set_route("support")
    metrics.add_event("refused")
    metrics.add_model_usage("route", "unknown", 1, 2, 3)
    assert usage.events == {"refused": 2}
    assert usage.route == "general"
    assert not usage.calls


def test_req_s14_05_cost_by_tokens_and_by_call(conversation_id, monkeypatch):
    with metrics.collect("api") as usage:
        for name in ("gpt-6-luna", "gpt-6-luna-2026-09-22", "text-embedding-3-small"):
            metrics.add_model_usage(name, name, 1_000_000, 1_000_000, 0)
        for _ in range(2):
            metrics.add_model_usage("search", "tavily-search", 1, 1, 0)
    monkeypatch.setitem(storage._prices["usd_per_million_tokens"], "gpt", {"input": 1, "output": 1})
    row = save(conversation_id, usage)
    assert {k: v["cost_usd"] for k, v in row["steps"].items()} == {
        "gpt-6-luna": 0.6,
        "gpt-6-luna-2026-09-22": 0.6,
        "text-embedding-3-small": 0.02,
        "search": 0.016,
    }
    assert row["cost_usd"] == 1.236


def test_req_s14_06_unknown_model_has_no_cost(conversation_id, caplog):
    with metrics.collect("api") as usage:
        metrics.add_model_usage("route", "gpt-6-luna", 1000, 0, 1)
        metrics.add_model_usage("support", "unknown", 10, 0, 1)
    row = save(conversation_id, usage)
    assert row["cost_usd"] is None
    assert row["steps"]["support"]["cost_usd"] is None
    assert row["steps"]["route"]["cost_usd"] == 0.0001
    assert [r.model for r in caplog.records if r.message == "metrics_price_missing"] == ["unknown"]


def test_req_s14_07_save_stores_totals_steps_route_and_events(conversation_id, unique_user_id):
    with metrics.collect("api") as usage:
        metrics.set_route("support")
        metrics.add_event("repaired")
        for name in ("gpt-6-luna", "claude-haiku-5-5", "gpt-6-luna"):
            metrics.add_model_usage("support", name, 5, 2, 10)
        metrics.add_model_usage("route", "gpt-6-luna", 2, 1, 5)
    row = save(conversation_id, usage, outcome="error")
    assert row == dict(
        request_id=row["request_id"],
        conversation_id=conversation_id,
        user_id=unique_user_id,
        kind="chat",
        route="support",
        created_at=row["created_at"],
        latency_ms=100,
        input_tokens=17,
        output_tokens=7,
        cost_usd=0.000005,
        events={"repaired": 1},
        outcome="error",
        steps={
            "support": dict(
                latency_ms=30,
                model_calls=3,
                input_tokens=15,
                output_tokens=6,
                cost_usd=0.0000045,
                models=["claude-haiku-5-5", "gpt-6-luna"],
            ),
            "route": dict(
                latency_ms=5, model_calls=1, input_tokens=2, output_tokens=1, cost_usd=0.0000007, models=["gpt-6-luna"]
            ),
        },
    )
    no_calls = metrics.Usage()
    no_calls.node_ms["prepare"] = 250
    empty = save(conversation_id, no_calls)
    assert empty["steps"] == {}
    assert empty["cost_usd"] == empty["input_tokens"] == empty["output_tokens"] == 0
    assert empty["outcome"] == "ok"


def test_req_s14_08_save_updates_prometheus(conversation_id, monkeypatch):
    def samples():
        return [
            REGISTRY.get_sample_value("getnet_chat_requests_total", dict(kind="chat", route="none", outcome="error")),
            REGISTRY.get_sample_value("getnet_chat_latency_seconds_count"),
            REGISTRY.get_sample_value("getnet_chat_latency_seconds_sum"),
            REGISTRY.get_sample_value("getnet_chat_events_total", dict(event="refused")),
            REGISTRY.get_sample_value("getnet_model_cost_usd_total"),
        ]

    with metrics.collect("api") as usage:
        metrics.add_event("refused")
        metrics.add_event("refused")
        metrics.add_model_usage("search", "tavily-search", 0, 0, 0)
    before = samples()
    save(conversation_id, usage, 1500, outcome="error")
    after = samples()
    assert [a - b for a, b in zip(after, before)] == pytest.approx([1, 1, 1.5, 2, 0.008])
    with metrics.collect("api") as unknown:
        metrics.add_model_usage("search", "unknown", 1, 2, 3)
    save(conversation_id, unknown, kind="human_service")
    assert samples() == after
    monkeypatch.setattr(storage, "connection", Mock(side_effect=RuntimeError))
    with pytest.raises(RuntimeError):
        save(conversation_id, usage, outcome="error")
    assert samples()[0] == after[0] + 1


def test_req_s14_09_http_status_is_counted():
    args = ("getnet_http_responses_total", {"status": "404"})
    before = REGISTRY.get_sample_value(*args) or 0
    metrics.observe_http(404)
    assert REGISTRY.get_sample_value(*args) == before + 1


def test_req_s14_20_series_start_at_zero():
    series = [("getnet_chat_events_total", dict(event=e)) for e in get_args(MetricsEvent)]
    series += [
        ("getnet_chat_requests_total", dict(kind="chat", route=r, outcome=o))
        for r, o in product((*get_args(Route), "blocked", "none"), get_args(Outcome))
    ]
    for name, labels in series:
        assert REGISTRY.get_sample_value(name, labels) is not None
    script = """
import json
import sys
import app.metrics
from prometheus_client import REGISTRY
for name, labels in json.loads(sys.argv[1]):
    assert REGISTRY.get_sample_value(name, labels) == 0.0
"""
    subprocess.run([sys.executable, "-c", script, json.dumps(series)], check=True)


def test_req_s14_10_ticket_gauges_at_scrape(conversation_id, unique_user_id, monkeypatch):
    def add_ticket(key, opened, author):
        ticket = str(uuid4())
        conn.execute(
            """INSERT INTO tickets
            (ticket_id,conversation_id,status,trigger,reason,route,agents,language,opened_at)
            VALUES (%s,%s,'open','merchant_request','help','support','{}','en',%s)""",
            (ticket, key, opened),
        )
        conn.execute("INSERT INTO ticket_messages(ticket_id,author,body) VALUES (%s,%s,'help')", (ticket, author))

    second = str(uuid4())
    wait = "getnet_oldest_ticket_wait_seconds"
    with connection() as conn, conn.transaction(force_rollback=True):
        conn.execute("INSERT INTO conversations VALUES (%s,%s,now(),now())", (second, unique_user_id))
        conn.execute(
            sql.SQL(
                "CREATE TEMP VIEW tickets AS SELECT * FROM public.tickets WHERE conversation_id IN ({}, {})"
            ).format(sql.Literal(conversation_id), sql.Literal(second))
        )
        monkeypatch.setattr(storage, "connection", lambda: nullcontext(conn))
        assert REGISTRY.get_sample_value("getnet_open_tickets") == 0
        assert REGISTRY.get_sample_value(wait) == 0
        now = conn.execute("SELECT now()").fetchone()[0]
        add_ticket(conversation_id, datetime(2020, 1, 1, tzinfo=UTC), "merchant")
        assert REGISTRY.get_sample_value("getnet_open_tickets") == 1
        assert REGISTRY.get_sample_value(wait) >= (now - datetime(2020, 1, 1, tzinfo=UTC)).total_seconds()
        add_ticket(second, datetime(2018, 1, 1, tzinfo=UTC), "operator")
        assert REGISTRY.get_sample_value("getnet_open_tickets") == 2
        assert REGISTRY.get_sample_value(wait) < (now - datetime(2019, 1, 1, tzinfo=UTC)).total_seconds()
    monkeypatch.setattr(storage, "connection", Mock(side_effect=RuntimeError))
    CollectorRegistry(auto_describe=True).register(storage.TicketCollector())


def test_req_s14_11_request_row_or_none(conversation_id):
    assert metrics.request("not-a-uuid") is None
    assert metrics.request(str(uuid4())) is None
    assert save(conversation_id, metrics.Usage())["conversation_id"] == conversation_id


def test_req_s14_12_conversation_totals_and_requests(conversation_id, unique_user_id):
    assert metrics.conversation("invalid") is None
    assert metrics.conversation(str(uuid4())) is None
    assert metrics.conversation(conversation_id)["requests"] == []
    with metrics.collect("api") as usage:
        metrics.add_model_usage("route", "gpt-6-luna", 1000, 100, 1)
    rows = [save(conversation_id, usage, i) for i in (1, 2, 3)]
    with connection() as conn:
        conn.execute(
            "UPDATE request_metrics SET created_at = now() - latency_ms * interval '1 second' WHERE conversation_id = %s",
            (conversation_id,),
        )
    data = metrics.conversation(conversation_id)
    assert data["user_id"] == unique_user_id
    assert data["conversation_id"] == conversation_id
    assert [r["request_id"] for r in data["requests"]] == [r["request_id"] for r in reversed(rows)]
    for item in data["requests"]:
        assert set(item) == {"request_id", "kind", "route", "created_at", "latency_ms", "cost_usd", "outcome"}
    totals = data["totals"]
    assert totals["requests"] == 3
    assert totals["latency_ms"] == 6
    assert totals["input_tokens"] == 3000
    assert totals["output_tokens"] == 300
    assert totals["cost_usd"] == 0.00045


@pytest.fixture
def period():
    start = datetime(2020, 1, 1, tzinfo=UTC) + timedelta(microseconds=uuid4().int % 30_000_000_000_000)
    return start, start + timedelta(microseconds=2)


def test_req_s14_13_summary_counts_the_period(conversation_id, period):
    start, end = period
    for instant, kind in [
        (start - timedelta(microseconds=1), "chat"),
        (start, "chat"),
        (end - timedelta(microseconds=1), "human_service"),
        (end, "handoff_summary"),
    ]:
        row = save(conversation_id, metrics.Usage(), kind=kind)
        with connection() as conn:
            conn.execute("UPDATE request_metrics SET created_at=%s WHERE request_id=%s", (instant, row["request_id"]))
    data = metrics.summary(start.replace(tzinfo=None), end)
    assert data["start"] == start.isoformat()
    assert data["end"] == end.isoformat()
    assert data["totals"]["requests"] == 2
    assert {k: v["requests"] for k, v in data["by_kind"].items()} == {"chat": 1, "human_service": 1}


def test_req_s14_14_totals_have_percentiles_and_rates(conversation_id, period):
    empty = metrics.summary(*period)
    assert empty["by_kind"] == {}
    with metrics.collect("api") as usage:
        for event in (
            "refused",
            "refused",
            "unconfirmed",
            "escalated",
            "repaired",
            "supervisor_failure",
            "supervisor_failure",
        ):
            metrics.add_event(event)
        metrics.add_model_usage("route", "unknown", 1, 2, 3)
    save(conversation_id, usage, outcome="error")
    with metrics.collect("api") as known:
        metrics.add_model_usage("search", "tavily-search", 0, 0, 0)
    save(conversation_id, known, 200)
    save(conversation_id, known, 300)
    thirds = metrics.conversation(conversation_id)["totals"]
    for name in ("error_rate", "refusal_rate", "unconfirmed_rate", "repair_rate", "escalation_rate"):
        assert thirds[name] == 0.3333
    save(conversation_id, known, 4000)
    totals = metrics.conversation(conversation_id)["totals"]
    assert totals == dict(
        requests=4,
        latency_ms=4600,
        input_tokens=1,
        output_tokens=2,
        cost_usd=0.024,
        unpriced_requests=1,
        failed_requests=1,
        supervisor_failures=2,
        handoff_exits=0,
        latency_ms_p50=200,
        latency_ms_p95=4000,
        error_rate=0.25,
        refusal_rate=0.25,
        unconfirmed_rate=0.25,
        repair_rate=0.25,
        escalation_rate=0.25,
        clarify_rate=0,
        partial_answer_rate=0,
        handoff_offer_rate=0,
        router_fallback_rate=0,
    )
    assert empty["totals"] == {key: None if key.endswith(("_rate", "_p50", "_p95")) else 0 for key in totals}
    with metrics.collect("api") as extra:
        for event in (
            "clarified",
            "partial_answer",
            "handoff_offered",
            "router_fallback",
            "handoff_left",
            "handoff_left",
        ):
            metrics.add_event(event)
    for usage, kind in ((extra, "chat"), (known, "chat"), (known, "chat"), (known, "human_service")):
        row = save(conversation_id, usage, kind=kind)
        with connection() as conn:
            conn.execute("UPDATE request_metrics SET created_at=%s WHERE request_id=%s", (period[0], row["request_id"]))
    report = metrics.summary(*period)
    thirds = report["by_kind"]["chat"]
    totals = report["totals"]
    for name in ("clarify_rate", "partial_answer_rate", "handoff_offer_rate", "router_fallback_rate"):
        assert thirds[name] == 0.3333
        assert totals[name] == 0.25
    assert totals["handoff_exits"] == 2


def test_req_s14_15_results_are_json_ready(conversation_id):
    row = save(conversation_id, metrics.Usage())
    instant = datetime.fromisoformat(row["created_at"])
    data = metrics.conversation(conversation_id)
    assert row["created_at"].endswith("+00:00")
    assert data["started_at"].endswith("+00:00")
    json.dumps([row, data, metrics.summary(instant, instant + timedelta(seconds=1))])


def test_req_s14_21_costs_are_in_dollars(conversation_id):
    with metrics.collect("api") as usage:
        metrics.add_model_usage("route", "gpt-6-luna", 1000, 0, 0)
    row = save(conversation_id, usage)
    instant = datetime.fromisoformat(row["created_at"])
    data = metrics.conversation(conversation_id)
    report = metrics.summary(instant, instant + timedelta(seconds=1))
    for part in (
        row,
        row["steps"]["route"],
        data["totals"],
        data["requests"][0],
        report["totals"],
        report["by_kind"]["chat"],
    ):
        assert [key for key in part if "cost" in key] == ["cost_usd"]
    assert row["cost_usd"] == 0.0001
    assert REGISTRY.get_sample_value("getnet_model_cost_usd_total") >= 0.0001
    assert b"getnet_model_cost_usd_total " in generate_latest(REGISTRY)
    assert {m.name for m in REGISTRY.collect() if "cost" in m.name} == {"getnet_model_cost_usd"}
