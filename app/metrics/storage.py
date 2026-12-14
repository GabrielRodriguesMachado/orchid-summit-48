import json
from decimal import Decimal
from pathlib import Path
from typing import get_args

from prometheus_client import REGISTRY, Counter, Histogram
from prometheus_client.core import GaugeMetricFamily
from psycopg.types.json import Jsonb

from app.common import MetricsEvent, MetricsKind, ModelUsage, Outcome, Route, connection, get_logger

from .collector import Usage

_prices = json.loads(Path(__file__).with_name("model_prices.json").read_text(), parse_float=Decimal)
_logger = get_logger(__name__)
_requests = Counter("getnet_chat_requests", "Requests by outcome", ["kind", "route", "outcome"])
_latency = Histogram(
    "getnet_chat_latency_seconds", "Chat latency", buckets=(0.5, 1, 2, 4, 8, 12, 16, 20, 25, 30, 40, 60)
)
_events = Counter("getnet_chat_events", "Request events", ["event"])
_cost = Counter("getnet_model_cost_usd", "Model and search cost in USD")
_http = Counter("getnet_http_responses", "HTTP responses", ["status"])

for event in get_args(MetricsEvent):
    _events.labels(event)
for route in (*get_args(Route), "blocked", "none"):
    for outcome in get_args(Outcome):
        _requests.labels("chat", route, outcome)


def observe_http(status: int) -> None:
    _http.labels(str(status)).inc()


class TicketCollector:
    def describe(self):
        yield GaugeMetricFamily("getnet_open_tickets", "Open tickets")
        yield GaugeMetricFamily("getnet_oldest_ticket_wait_seconds", "Longest wait for an operator")

    def collect(self):
        with connection() as conn:
            row = conn.execute("""
                SELECT count(*), coalesce(extract(epoch FROM now() - min(coalesce(
                    (SELECT max(created_at) FROM ticket_messages m
                     WHERE m.ticket_id = t.ticket_id AND author = 'operator'), opened_at))), 0)
                FROM tickets t WHERE status = 'open'
            """).fetchone()
        assert row is not None
        for gauge, value in zip(self.describe(), row, strict=True):
            gauge.add_metric([], float(value))
            yield gauge


REGISTRY.register(TicketCollector())


def _price(call: ModelUsage) -> Decimal | None:
    if call.model in _prices["usd_per_call"]:
        return _prices["usd_per_call"][call.model]
    rates = _prices["usd_per_million_tokens"]
    prefix = max((key for key in rates if call.model.startswith(key)), key=len, default=None)
    if prefix is None:
        _logger.warning("metrics_price_missing", extra={"model": call.model})
        return None
    rate = rates[prefix]
    return (call.input_tokens * rate["input"] + call.output_tokens * rate["output"]) / 1_000_000


def save(
    request_id: str, conversation_id: str, kind: MetricsKind, usage: Usage, latency_ms: int, *, outcome: Outcome = "ok"
) -> None:
    steps = {}
    inputs = outputs = 0
    total = Decimal(0)
    for step in usage.calls.keys() | usage.node_ms.keys() if usage.calls else ():
        calls = usage.calls.get(step, [])
        prices = [_price(call) for call in calls]
        cost = None if None in prices else sum(p for p in prices if p is not None)
        total = total + cost if total is not None and cost is not None else None
        step_inputs = sum(c.input_tokens for c in calls)
        step_outputs = sum(c.output_tokens for c in calls)
        inputs += step_inputs
        outputs += step_outputs
        steps[step] = dict(
            latency_ms=usage.node_ms[step] if step in usage.node_ms else sum(c.latency_ms for c in calls),
            model_calls=len(calls),
            input_tokens=step_inputs,
            output_tokens=step_outputs,
            cost_usd=float(cost) if cost is not None else None,
            models=sorted({c.model for c in calls}),
        )

    _requests.labels(kind, usage.route or "none", outcome).inc()
    if kind == "chat":
        _latency.observe(latency_ms / 1000)
    for event, count in usage.events.items():
        _events.labels(event).inc(count)
    if total is not None:
        total = round(total, 6)
        _cost.inc(float(total))
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO request_metrics
                (request_id, conversation_id, kind, route, latency_ms, input_tokens, output_tokens,
                 cost_usd, steps, events, outcome)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
            (
                request_id,
                conversation_id,
                kind,
                usage.route,
                latency_ms,
                inputs,
                outputs,
                total,
                Jsonb(steps),
                Jsonb(usage.events),
                outcome,
            ),
        )
