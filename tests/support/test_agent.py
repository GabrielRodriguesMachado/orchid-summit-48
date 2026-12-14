import json
import logging
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock, call

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.common import (
    TIMEZONE_LABEL,
    TOOL_FAILED,
    Receivable,
    ServiceRequest,
    Terminal,
    Ticket,
    TicketBrief,
    Transaction,
    TransactionTotal,
    get_settings,
)
from app.support import agent, run
from app.support.prompts import SYSTEM_PROMPT

DAY = date(2026, 12, 1)
NEXT = DAY + timedelta(days=1)
STAMP = datetime(2026, 12, 2, 2, 30, tzinfo=UTC)
LOCAL = {"date": "2026-12-01", "time": "23:30"}
SALE = Transaction("private-transaction", STAMP, Decimal("89.90"), "credit", "declined", "ADQ 4-91", None)
READS = {
    "get_receivables_schedule": "receivables_schedule",
    "get_recent_transactions": "recent_transactions",
    "get_terminal_status": "terminal_status",
    "get_support_tickets": "tickets_of",
    "get_service_requests": "service_requests",
}


def request(name, index=0, **args):
    return AIMessage("", tool_calls=[{"id": str(index), "name": name, "args": args}])


@pytest.fixture
def invoke(context, scripted_model, fakes):
    def execute(name, **args):
        model = scripted_model([request(name, **args), AIMessage("final draft")])
        result = run("merchant question", [], context, model=model)
        assert result.draft == "final draft"
        _, tool_message, _ = result.messages
        assert isinstance(tool_message, ToolMessage)
        return tool_message

    return execute


@pytest.fixture
def read(invoke):
    def data(name, **args):
        response = invoke(name, **args)
        assert response.status == "success"
        return json.loads(response.text)

    return data


def test_req_s05_01_system_prompt_is_guarded_and_has_local_date(monkeypatch, context, scripted_model):
    monkeypatch.setattr(agent, "local_today", lambda: DAY)
    monkeypatch.setattr(agent, "guard_prompt", lambda prompt: "marked " + prompt)
    history = [HumanMessage("previous", id=None), AIMessage("answer")]
    original = deepcopy(history)
    model = scripted_model([AIMessage("done")])
    run("question", history, context, model=model)
    system, *rest = model.calls[0]
    assert system.type == "system"
    assert system.text == "marked " + SYSTEM_PROMPT.format(today="2026-12-01")
    assert [(m.type, m.text) for m in rest] == [("human", "previous"), ("ai", "answer"), ("human", "question")]
    assert history == original


def test_req_s05_02_default_model_and_model_error(monkeypatch, context, scripted_model):
    constructor = Mock(return_value=scripted_model([AIMessage("done")]))
    monkeypatch.setattr(agent, "ChatOpenAI", constructor)
    run("question", [], context)
    settings = get_settings()
    constructor.assert_called_once_with(
        model=settings.chat_model, timeout=settings.model_timeout_seconds, max_retries=1
    )
    with pytest.raises(RuntimeError) as caught:
        run("question", [], context, model=scripted_model([]))
    assert isinstance(caught.value.__cause__, StopIteration)


def test_req_s05_03_seventh_tool_call_is_not_executed(context, scripted_model, fakes):
    script = [request("get_terminal_status", i) for i in range(8)]
    result = run("question", [], context, model=scripted_model([*script, AIMessage("done")]))
    assert fakes.terminal_status.call_count == 6
    assert [m.status for m in result.messages if isinstance(m, ToolMessage)] == ["success"] * 6 + ["error"] * 2
    assert result.draft == "done"


def test_req_s05_04_merchant_comes_from_the_context(context, scripted_model, fakes):
    assert {t.name for t in agent.TOOLS} == set(READS) | {"propose_technical_visit"}
    for tool in agent.TOOLS:
        assert not {"runtime", "user_id"}.intersection(tool.tool_call_schema.model_json_schema()["properties"])
    for user in [context.user_id, "second"]:
        script = [request(name, i, user_id="other") for i, name in enumerate(READS)]
        run("question", [], replace(context, user_id=user), model=scripted_model([*script, AIMessage("done")]))
    for name in READS.values():
        assert [c.args for c in getattr(fakes, name).call_args_list] == [(context.user_id,), ("second",)]


def test_req_s05_05_receivables_parameters_and_result(context, read, fakes):
    sale = DAY - timedelta(days=1)
    fakes.receivables_schedule.return_value = [
        Receivable(sale, DAY, Decimal(amount), "paid", Decimal(gross), Decimal(fee))
        for amount, gross, fee in [("1.10", "1.20", "0.10"), ("2.20", "2.40", "0.20")]
    ]
    data = read(
        "get_receivables_schedule",
        start_date=DAY.isoformat(),
        end_date=NEXT.isoformat(),
        sale_date=sale.isoformat(),
        status="paid",
    )
    read("get_receivables_schedule")
    assert fakes.receivables_schedule.call_args_list == [
        call(context.user_id, sale_date=sale, start_date=DAY, end_date=NEXT, status="paid"),
        call(context.user_id, sale_date=None, start_date=None, end_date=None, status=None),
    ]
    group = {
        "expected_deposit_date": "2026-12-01",
        "status": "paid",
        "receivables": 2,
        "total": "3.30",
        "gross_amount": "R$ 3.60",
        "fees": "R$ 0.30",
    }
    expected = {
        "timezone": TIMEZONE_LABEL,
        "receivables": [
            {
                "sale_date": "2026-11-30",
                "expected_deposit_date": "2026-12-01",
                "amount": "1.10",
                "status": "paid",
                "gross_amount": "R$ 1.20",
                "fees": "R$ 0.10",
            },
            {
                "sale_date": "2026-11-30",
                "expected_deposit_date": "2026-12-01",
                "amount": "2.20",
                "status": "paid",
                "gross_amount": "R$ 2.40",
                "fees": "R$ 0.20",
            },
        ],
        "totals": {
            "by_sale_date": [{"sale_date": "2026-11-30", **group}],
            "by_expected_deposit_date": [group],
            "all_rows": "3.30",
            "gross_amount": "R$ 3.60",
            "fees": "R$ 0.30",
        },
    }
    assert json.dumps(data) == json.dumps(expected)


def test_req_s05_06_transactions_parameters_and_result(context, read, fakes):
    fakes.recent_transactions.return_value = [SALE]
    data = read(
        "get_recent_transactions", start_date=DAY.isoformat(), end_date=NEXT.isoformat(), status="declined", limit=15
    )
    read("get_recent_transactions")
    assert fakes.recent_transactions.call_args_list == [
        call(context.user_id, start_date=DAY, end_date=NEXT, status="declined", limit=15),
        call(context.user_id, start_date=None, end_date=None, status=None, limit=10),
    ]
    expected = {
        "timezone": TIMEZONE_LABEL,
        "transactions": [
            {
                **LOCAL,
                "amount": "89.90",
                "payment_method": "credit",
                "status": "declined",
                "error_code": "ADQ 4-91",
                "card_last4": None,
            }
        ],
        "totals": [],
    }
    assert json.dumps(data) == json.dumps(expected)


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("get_recent_transactions", {"limit": 0}),
        ("get_recent_transactions", {"limit": 21}),
        ("get_recent_transactions", {"status": "refused"}),
        ("get_receivables_schedule", {"status": "approved"}),
        *[
            ("get_receivables_schedule", {"sale_date": d})
            for d in ["yesterday", "0", 86400, "2026-12-01T00:00:00", "2026-12-1", "2026-02-30"]
        ],
        ("get_recent_transactions", {"start_date": 86400}),
    ],
)
def test_req_s05_07_invalid_parameters_do_not_reach_accounts(invoke, fakes, name, args):
    assert invoke(name, **args).status == "error"
    assert not fakes.mock_calls


@pytest.mark.parametrize("limit", [1, 20])
def test_req_s05_07_valid_bounds(read, fakes, limit):
    read("get_recent_transactions", start_date="2026-12-01", limit=limit)
    assert fakes.recent_transactions.call_args.kwargs == dict(start_date=DAY, end_date=None, status=None, limit=limit)


@pytest.fixture
def records(fakes, context):
    fakes.recent_transactions.return_value = [SALE]
    fakes.terminal_status.return_value = [Terminal("private-terminal", "Get Clássica", "offline", STAMP)]
    fakes.service_requests.return_value = [
        ServiceRequest("VT-1", context.user_id, "technical_visit", "Repair", "requested", STAMP)
    ]
    brief = TicketBrief("merchant_request", "private-reason", "support", ["support"], "en")
    ticket = Ticket(
        "GN-0", context.user_id, context.conversation_id, "open", brief, STAMP, None, None, None, "private-briefing"
    )
    fakes.tickets_of.return_value = [
        ticket,
        *[
            replace(
                ticket,
                ticket_id=f"GN-{i}",
                status="closed",
                closed_at=STAMP,
                summary="[NAME_1] scheduled replacement for 14 December.",
                closed_by="merchant",
            )
            for i in range(1, 7)
        ],
    ]


def test_req_s05_08_terminal_result(read, records):
    expected = {
        "timezone": TIMEZONE_LABEL,
        "terminals": [{"model": "Get Clássica", "connection_status": "offline", "last_contact": LOCAL}],
    }
    assert json.dumps(read("get_terminal_status")) == json.dumps(expected)


def test_req_s05_09_first_five_tickets_without_private_fields(read, records):
    expected = {
        "timezone": TIMEZONE_LABEL,
        "tickets": [
            {"ticket_id": "GN-0", "status": "open", "opened_at": LOCAL, "closed_at": None, "summary": None},
            *[
                {
                    "ticket_id": f"GN-{i}",
                    "status": "closed",
                    "opened_at": LOCAL,
                    "closed_at": LOCAL,
                    "summary": "[NAME_1] scheduled replacement for 14 December.",
                }
                for i in range(1, 5)
            ],
        ],
    }
    assert json.dumps(read("get_support_tickets")) == json.dumps(expected)


def test_req_s05_10_service_request_result(read, records):
    expected = {
        "timezone": TIMEZONE_LABEL,
        "service_requests": [
            {
                "protocol": "VT-1",
                "kind": "technical_visit",
                "reason": "Repair",
                "status": "requested",
                "requested_at": LOCAL,
            }
        ],
    }
    assert json.dumps(read("get_service_requests")) == json.dumps(expected)


@pytest.mark.parametrize("name", READS)
def test_req_s05_11_results_name_the_zone_and_hide_ids(invoke, records, name):
    content = invoke(name).text
    data = json.loads(content)
    assert next(iter(data)) == "timezone" and data["timezone"] == TIMEZONE_LABEL
    assert "private-" not in content
    assert not any(
        key in content for key in ("transaction_id", "terminal_id", "action_id", "user_id", "conversation_id")
    )
    if name == "get_terminal_status":
        assert "Get Clássica" in content


def test_req_s05_12_receivable_totals_by_sale_and_deposit_date(read, fakes):
    def totals(*rows):
        fakes.receivables_schedule.return_value = list(rows)
        return read("get_receivables_schedule")["totals"]

    first = Receivable(NEXT, NEXT, Decimal("0.10"), "scheduled")
    second = replace(first, amount=Decimal("0.20"))
    same = totals(first, second)
    for key in ("by_sale_date", "by_expected_deposit_date"):
        (group,) = same[key]
        assert (group["total"], group["receivables"]) == ("0.30", 2)
    split = totals(first, replace(second, sale_date=DAY))
    assert [(g["sale_date"], g["total"]) for g in split["by_sale_date"]] == [
        ("2026-12-02", "0.10"),
        ("2026-12-01", "0.20"),
    ]
    assert split["by_expected_deposit_date"] == same["by_expected_deposit_date"]
    statuses = totals(first, replace(second, status="paid"))
    for key in ("by_sale_date", "by_expected_deposit_date"):
        assert [(g["status"], g["total"]) for g in statuses[key]] == [("scheduled", "0.10"), ("paid", "0.20")]
    mixed = totals(replace(first, gross_amount=Decimal("0.11"), fees=Decimal("0.01")), second)
    for item in [mixed, mixed["by_sale_date"][0], mixed["by_expected_deposit_date"][0]]:
        assert item["gross_amount"] is None and item["fees"] is None
    assert totals() == {
        "by_sale_date": [],
        "by_expected_deposit_date": [],
        "all_rows": "0",
        "gross_amount": "R$ 0",
        "fees": "R$ 0",
    }


@pytest.mark.parametrize("net", ["97", "45", "48"])
def test_req_s05_12_unknown_sale_values_stay_null_after_filter(read, fakes, net):
    fakes.receivables_schedule.return_value = [Receivable(DAY, NEXT, Decimal(net), "scheduled")]
    data = read("get_receivables_schedule", start_date=NEXT.isoformat(), end_date=NEXT.isoformat())
    (row,) = data["receivables"]
    totals = data["totals"]
    (sale,) = totals["by_sale_date"]
    (deposit,) = totals["by_expected_deposit_date"]
    for item in [row, sale, deposit, totals]:
        assert item["gross_amount"] is None and item["fees"] is None
    assert row["amount"] == sale["total"] == deposit["total"] == totals["all_rows"] == net


def test_req_s05_17_transaction_totals_cover_rows_beyond_the_limit(context, read, fakes):
    approved = replace(SALE, status="approved", error_code=None, amount=Decimal("100.00"))
    fakes.recent_transactions.return_value = [approved, replace(approved, transaction_id="second")]
    fakes.transaction_totals.return_value = [TransactionTotal(DAY, "approved", 21, Decimal("2100.00"))]
    data = read("get_recent_transactions", start_date=DAY.isoformat(), end_date=NEXT.isoformat(), limit=2)
    expected = [{"date": "2026-12-01", "status": "approved", "transactions": 21, "total": "2100.00"}]
    assert json.dumps(data["totals"]) == json.dumps(expected)
    read("get_recent_transactions", end_date=NEXT.isoformat())
    read("get_recent_transactions", start_date=DAY.isoformat())
    fakes.recent_transactions.return_value = [replace(SALE, created_at=STAMP + timedelta(days=1)), SALE]
    read("get_recent_transactions", status="declined")
    fakes.recent_transactions.return_value = []
    assert read("get_recent_transactions")["totals"] == []
    assert fakes.transaction_totals.call_args_list == [
        call(context.user_id, start_date=DAY, end_date=NEXT, status=None),
        call(context.user_id, start_date=None, end_date=NEXT, status=None),
        call(context.user_id, start_date=DAY, end_date=None, status=None),
        call(context.user_id, start_date=DAY, end_date=NEXT, status="declined"),
    ]


def test_req_s05_13_proposal_returns_the_text_of_actions(context, scripted_model, invoke, fakes):
    run("question", [], context, model=scripted_model([AIMessage("done")]))
    fakes.propose.assert_not_called()
    fakes.propose.return_value = "prepared"
    assert invoke("propose_technical_visit", reason="Repair").text == "prepared"
    assert fakes.mock_calls == [call.propose(context, "Repair")]


@pytest.mark.parametrize(
    ("name", "function"),
    [*READS.items(), ("propose_technical_visit", "propose"), ("get_recent_transactions", "transaction_totals")],
)
def test_req_s05_14_failed_tool_continues_the_run(invoke, fakes, caplog, name, function):
    fakes.recent_transactions.return_value = [SALE]
    getattr(fakes, function).side_effect = ConnectionError("secret-detail")
    response = invoke(name, **({"reason": "Repair"} if function == "propose" else {}))
    assert response.status == "error"
    assert response.text == TOOL_FAILED.format(tool=name)
    (record,) = [r for r in caplog.records if r.msg == "tool_failed"]
    assert record.error_type == "ConnectionError" and record.tool == name
    assert "secret-detail" not in str([vars(r) for r in caplog.records])


def test_req_s05_15_result_fields(context, scripted_model, fakes):
    model = scripted_model([request("get_terminal_status"), AIMessage([{"type": "text", "text": "draft"}])])
    result = run("question", [HumanMessage("earlier"), AIMessage("answer")], context, model=model)
    assert result.agents == ["support"] and result.sources == [] and result.ticket_id is None
    assert [m.type for m in result.messages] == ["ai", "tool", "ai"]
    assert result.messages[-1].text == result.draft == "draft"


def test_req_s05_16_run_log_has_metadata_only(context, scripted_model, records, caplog):
    caplog.set_level(logging.INFO)
    model = scripted_model(
        [request("get_terminal_status"), request("get_support_tickets", 1), AIMessage("private draft")]
    )
    run("private question", [], context, model=model)
    (record,) = [r for r in caplog.records if r.msg == "support_run"]
    assert record.tools == ["get_terminal_status", "get_support_tickets"]
    assert record.duration_ms >= 0
    logs = str([vars(r) for r in caplog.records])
    for value in ["private question", "private draft", "Get Clássica", "scheduled replacement", TIMEZONE_LABEL]:
        assert value not in logs
