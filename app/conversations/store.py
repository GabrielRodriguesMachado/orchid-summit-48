from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from app.common import connection, get_logger, get_settings

logger = get_logger(__name__)

_STALE = """
    FROM conversations c
    WHERE c.last_activity_at < %(before)s
      AND NOT EXISTS (
          SELECT 1 FROM tickets t
          LEFT JOIN ticket_messages m ON m.ticket_id = t.ticket_id
          WHERE t.conversation_id = c.conversation_id
            AND (t.status = 'open' OR (m.delivered_at IS NULL AND m.created_at >= %(before)s))
      )
"""


def resolve(user_id: str, *, pinned_conversation_id: str | None = None) -> str:
    with connection() as conn:
        if pinned_conversation_id is not None:
            row = conn.execute(
                """UPDATE conversations SET last_activity_at = now()
                   WHERE user_id = %s AND conversation_id = %s RETURNING conversation_id""",
                (user_id, UUID(pinned_conversation_id)),
            ).fetchone()
            if row is None:
                raise ValueError("Unknown conversation for merchant")
        else:
            row = conn.execute(
                """UPDATE conversations SET last_activity_at = now()
                   WHERE conversation_id = (
                       SELECT conversation_id FROM conversations
                       WHERE user_id = %s AND last_activity_at >= now() - make_interval(hours => %s)
                       ORDER BY last_activity_at DESC LIMIT 1
                   ) RETURNING conversation_id""",
                (user_id, get_settings().conversation_idle_hours),
            ).fetchone()
        new = row is None
        if row is None:
            row = next(
                conn.execute(
                    """INSERT INTO conversations (conversation_id, user_id, started_at, last_activity_at)
                   VALUES (gen_random_uuid(), %s, now(), now()) RETURNING conversation_id""",
                    (user_id,),
                )
            )
    conversation_id = str(row[0])
    logger.info("conversation_resolved", extra={"conversation_id": conversation_id, "new_conversation": new})
    return conversation_id


def conversation_ids(user_id: str) -> list[str]:
    with connection() as conn:
        return [
            str(row[0])
            for row in conn.execute(
                "SELECT conversation_id FROM conversations WHERE user_id = %s ORDER BY started_at", (user_id,)
            )
        ]


def delete_user(user_id: str) -> None:
    with connection() as conn:
        conn.execute("DELETE FROM conversations WHERE user_id = %s", (user_id,))


def stale(before: datetime) -> list[tuple[str, str]]:
    with connection() as conn:
        return [
            (user_id, str(cid))
            for user_id, cid in conn.execute(
                "SELECT c.user_id, c.conversation_id " + _STALE + " ORDER BY c.last_activity_at", {"before": before}
            )
        ]


def is_stale(conversation_id: str, before: datetime) -> bool:
    with connection() as conn:
        return (
            conn.execute(
                "SELECT 1 " + _STALE + " AND c.conversation_id = %(id)s", {"before": before, "id": conversation_id}
            ).fetchone()
            is not None
        )


def delete(conversation_ids: Sequence[str]) -> None:
    with connection() as conn:
        conn.execute("DELETE FROM conversations WHERE conversation_id = ANY(%s::uuid[])", (list(conversation_ids),))
