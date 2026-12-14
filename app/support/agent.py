import json
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal
from time import perf_counter
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from langchain.agents import create_agent
from langchain.agents.middleware import ToolCallLimitMiddleware
from langchain.tools import ToolRuntime, tool
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI
from pydantic import BeforeValidator, Field

from app import accounts, actions, handoff
from app.common import (
    TIMEZONE,
    TIMEZONE_LABEL,
    AgentResult,
    Receivable,
    RequestContext,
    get_logger,
    get_settings,
    guard_prompt,
    local_today,
    tool_failure,
)

from .prompts import SYSTEM_PROMPT

ZONE = ZoneInfo(TIMEZONE)


def _check_day(value: object) -> str | None:
    if value is None or isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return value
    raise ValueError("Expected YYYY-MM-DD")


Day = Annotated[date | None, BeforeValidator(_check_day)]


def _result(**data: object) -> str:
    return json.dumps({"timezone": TIMEZONE_LABEL, **data}, ensure_ascii=False, default=str)


def _instant(value: datetime) -> dict[str, str]:
    local = value.astimezone(ZONE)
    return {"date": local.date().isoformat(), "time": local.strftime("%H:%M")}


def _brl(values: Iterable[Decimal | None]) -> str | None:
    total = Decimal(0)
    for value in values:
        if value is None:
            return None
        total += value
    return f"R$ {total}"


def _amounts(rows: list[Receivable], key: str) -> dict[str, Decimal | str | None]:
    return {
        key: sum((r.amount for r in rows), Decimal(0)),
        "gross_amount": _brl(r.gross_amount for r in rows),
        "fees": _brl(r.fees for r in rows),
    }


def _groups(rows: list[Receivable], *, by_sale: bool) -> list[dict[str, object]]:
    groups: dict[tuple[date | None, date, str], list[Receivable]] = defaultdict(list)
    for row in rows:
        groups[row.sale_date if by_sale else None, row.expected_deposit_date, row.status].append(row)
    return [
        {
            **({"sale_date": sale} if sale else {}),
            "expected_deposit_date": deposit,
            "status": status,
            "receivables": len(group),
            **_amounts(group, "total"),
        }
        for (sale, deposit, status), group in groups.items()
    ]


@tool
def get_receivables_schedule(
    runtime: ToolRuntime[RequestContext],
    start_date: Day = None,
    end_date: Day = None,
    sale_date: Day = None,
    status: Literal["scheduled", "paid"] | None = None,
) -> str:
    """Return the merchant's receivables: sale date, expected deposit date, gross sale amount, fees deducted, amount to be deposited and status. Also returns the totals per sale date and per expected deposit date, and the total of all rows. sale_date selects the receivables of the sales of one day, as YYYY-MM-DD. start_date and end_date select the expected deposit dates, both included, as YYYY-MM-DD: they do not select sale dates. status selects scheduled or paid receivables. Without dates, it returns the receivables with an expected deposit date in the last 30 days or in the future."""
    try:
        rows = accounts.receivables_schedule(
            runtime.context.user_id, sale_date=sale_date, start_date=start_date, end_date=end_date, status=status
        )
        return _result(
            receivables=[
                {
                    "sale_date": r.sale_date,
                    "expected_deposit_date": r.expected_deposit_date,
                    "amount": r.amount,
                    "status": r.status,
                    "gross_amount": _brl([r.gross_amount]),
                    "fees": _brl([r.fees]),
                }
                for r in rows
            ],
            totals={
                "by_sale_date": _groups(rows, by_sale=True),
                "by_expected_deposit_date": _groups(rows, by_sale=False),
                **_amounts(rows, "all_rows"),
            },
        )
    except Exception as error:
        raise tool_failure("get_receivables_schedule", error, runtime.context.request_id) from None


@tool
def get_recent_transactions(
    runtime: ToolRuntime[RequestContext],
    start_date: Day = None,
    end_date: Day = None,
    status: Literal["approved", "declined"] | None = None,
    limit: Annotated[int, Field(ge=1, le=20)] = 10,
) -> str:
    """Return the merchant's most recent transactions, newest first, with date, time, amount, payment method, status and error code. Also returns the count and the total per date and status. The totals count every transaction of those dates, also the ones that the limit leaves out of the list. start_date and end_date select the transaction dates, both included, as YYYY-MM-DD. status selects approved or declined transactions. limit is the number of listed transactions, from 1 to 20."""
    try:
        user_id = runtime.context.user_id
        rows = accounts.recent_transactions(
            user_id, start_date=start_date, end_date=end_date, status=status, limit=limit
        )
        if start_date is None and end_date is None and rows:
            start_date = rows[-1].created_at.astimezone(ZONE).date()
            end_date = rows[0].created_at.astimezone(ZONE).date()
        totals = []
        if start_date is not None or end_date is not None:
            totals = accounts.transaction_totals(user_id, start_date=start_date, end_date=end_date, status=status)
        return _result(
            transactions=[
                {
                    **_instant(r.created_at),
                    "amount": r.amount,
                    "payment_method": r.payment_method,
                    "status": r.status,
                    "error_code": r.error_code,
                    "card_last4": r.card_last4,
                }
                for r in rows
            ],
            totals=[
                {"date": t.local_date, "status": t.status, "transactions": t.transactions, "total": t.total}
                for t in totals
            ],
        )
    except Exception as error:
        raise tool_failure("get_recent_transactions", error, runtime.context.request_id) from None


@tool
def get_terminal_status(runtime: ToolRuntime[RequestContext]) -> str:
    """Return the merchant's card machines: model, connection status and time of the last contact."""
    try:
        return _result(
            terminals=[
                {"model": t.model, "connection_status": t.connection_status, "last_contact": _instant(t.last_seen_at)}
                for t in accounts.terminal_status(runtime.context.user_id)
            ]
        )
    except Exception as error:
        raise tool_failure("get_terminal_status", error, runtime.context.request_id) from None


@tool
def get_support_tickets(runtime: ToolRuntime[RequestContext]) -> str:
    """Return the merchant's five most recent human support tickets: protocol, status, opening and closing times, and the summary of what the attendant did."""
    try:
        return _result(
            tickets=[
                {
                    "ticket_id": t.ticket_id,
                    "status": t.status,
                    "opened_at": _instant(t.opened_at),
                    "closed_at": _instant(t.closed_at) if t.closed_at else None,
                    "summary": t.summary,
                }
                for t in handoff.tickets_of(runtime.context.user_id)[:5]
            ]
        )
    except Exception as error:
        raise tool_failure("get_support_tickets", error, runtime.context.request_id) from None


@tool
def get_service_requests(runtime: ToolRuntime[RequestContext]) -> str:
    """Return the merchant's requests for a technical visit that were confirmed: protocol, reason, status and time of the request."""
    try:
        return _result(
            service_requests=[
                {
                    "protocol": r.protocol,
                    "kind": r.kind,
                    "reason": r.reason,
                    "status": r.status,
                    "requested_at": _instant(r.created_at),
                }
                for r in accounts.service_requests(runtime.context.user_id)
            ]
        )
    except Exception as error:
        raise tool_failure("get_service_requests", error, runtime.context.request_id) from None


@tool
def propose_technical_visit(runtime: ToolRuntime[RequestContext], reason: str) -> str:
    """Prepare a request for a technician to visit the merchant and repair or replace the card machine. It schedules nothing: the merchant must confirm in the next message."""
    try:
        return actions.propose(runtime.context, reason)
    except Exception as error:
        raise tool_failure("propose_technical_visit", error, runtime.context.request_id) from None


TOOLS = [
    get_receivables_schedule,
    get_recent_transactions,
    get_terminal_status,
    get_support_tickets,
    get_service_requests,
    propose_technical_visit,
]
for support_tool in TOOLS:
    support_tool.handle_tool_error = True


def run(
    message: str, history: Sequence[BaseMessage], context: RequestContext, *, model: BaseChatModel | None = None
) -> AgentResult:
    started = perf_counter()
    if model is None:
        settings = get_settings()
        model = ChatOpenAI(model=settings.chat_model, timeout=settings.model_timeout_seconds, max_retries=1)
    agent = create_agent(
        model,
        tools=TOOLS,
        context_schema=RequestContext,
        system_prompt=guard_prompt(SYSTEM_PROMPT.format(today=local_today().isoformat())),
        middleware=[ToolCallLimitMiddleware(run_limit=6, exit_behavior="continue")],
    )
    inputs = [*(item.model_copy() for item in history), HumanMessage(message)]
    messages = agent.invoke({"messages": inputs}, context=context)["messages"][len(inputs) :]
    get_logger(__name__).info(
        "support_run",
        extra={
            "tools": [m.name for m in messages if isinstance(m, ToolMessage)],
            "duration_ms": round((perf_counter() - started) * 1000),
        },
    )
    return AgentResult(messages[-1].text, ["support"], [], None, messages)
