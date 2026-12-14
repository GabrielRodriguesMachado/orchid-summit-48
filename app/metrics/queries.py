from datetime import UTC, datetime
from decimal import Decimal
from typing import LiteralString
from uuid import UUID

from psycopg.rows import dict_row

from app.common import connection

_TOTALS: LiteralString = """
    count(*) AS requests,
    coalesce(sum(latency_ms), 0) AS latency_ms,
    coalesce(sum(input_tokens), 0) AS input_tokens,
    coalesce(sum(output_tokens), 0) AS output_tokens,
    coalesce(sum(cost_usd), 0) AS cost_usd,
    count(*) FILTER (WHERE cost_usd IS NULL) AS unpriced_requests,
    count(*) FILTER (WHERE outcome = 'error') AS failed_requests,
    coalesce(sum((events->>'supervisor_failure')::int), 0) AS supervisor_failures,
    coalesce(sum((events->>'handoff_left')::int), 0) AS handoff_exits,
    percentile_disc(0.5) WITHIN GROUP (ORDER BY latency_ms) AS latency_ms_p50,
    percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms) AS latency_ms_p95,
    round(avg((outcome = 'error')::int), 4) AS error_rate,
    round(avg((events ? 'refused')::int), 4) AS refusal_rate,
    round(avg((events ? 'escalated')::int), 4) AS escalation_rate,
    round(avg((events ? 'repaired')::int), 4) AS repair_rate,
    round(avg((events ? 'unconfirmed')::int), 4) AS unconfirmed_rate,
    round(avg((events ? 'clarified')::int), 4) AS clarify_rate,
    round(avg((events ? 'partial_answer')::int), 4) AS partial_answer_rate,
    round(avg((events ? 'handoff_offered')::int), 4) AS handoff_offer_rate,
    round(avg((events ? 'router_fallback')::int), 4) AS router_fallback_rate
"""


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _json(row: dict) -> dict:
    for key, value in row.items():
        if isinstance(value, datetime):
            row[key] = _utc(value).isoformat()
        elif isinstance(value, UUID):
            row[key] = str(value)
        elif isinstance(value, Decimal):
            row[key] = float(value)
    return row


def request(request_id: str) -> dict[str, object] | None:
    try:
        key = UUID(request_id)
    except ValueError:
        return None
    with connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            """
            SELECT r.*, c.user_id FROM request_metrics r JOIN conversations c USING (conversation_id)
            WHERE request_id = %s
        """,
            (key,),
        ).fetchone()
        return _json(row) if row else None


def conversation(conversation_id: str) -> dict[str, object] | None:
    try:
        key = UUID(conversation_id)
    except ValueError:
        return None
    with connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            "SELECT conversation_id, user_id, started_at FROM conversations WHERE conversation_id = %s", (key,)
        ).fetchone()
        if row is None:
            return None
        totals = cur.execute(
            "SELECT " + _TOTALS + " FROM request_metrics WHERE conversation_id = %s", (key,)
        ).fetchone()
        assert totals is not None
        requests = cur.execute(
            """
            SELECT request_id, kind, route, created_at, latency_ms, cost_usd, outcome
            FROM request_metrics WHERE conversation_id = %s ORDER BY created_at
        """,
            (key,),
        )
        return {**_json(row), "totals": _json(totals), "requests": [_json(item) for item in requests]}


def summary(start: datetime, end: datetime) -> dict[str, object]:
    start, end = _utc(start), _utc(end)
    with connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            "SELECT kind, "
            + _TOTALS
            + """
            FROM request_metrics WHERE created_at >= %s AND created_at < %s
            GROUP BY GROUPING SETS ((), (kind))
        """,
            (start, end),
        )
        by_kind = {row.pop("kind"): _json(row) for row in rows}
        totals = by_kind.pop(None)
        return {"start": start.isoformat(), "end": end.isoformat(), "totals": totals, "by_kind": by_kind}
