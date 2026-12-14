from langchain_core.language_models import BaseChatModel

from app.common import MessageAuthor, RequestContext, Ticket, TicketBrief, TicketMessage, TicketStatus


def open_ticket(context: RequestContext, brief: TicketBrief, *, briefing: str | None = None) -> Ticket:
    raise NotImplementedError


def active_ticket(user_id: str) -> Ticket | None:
    raise NotImplementedError


def get_ticket(ticket_id: str) -> Ticket | None:
    raise NotImplementedError


def list_tickets(status: TicketStatus | None = None) -> list[Ticket]:
    raise NotImplementedError


def tickets_of(user_id: str) -> list[Ticket]:
    raise NotImplementedError


def add_message(ticket_id: str, author: MessageAuthor, text: str, *, operator_id: str | None = None) -> None:
    raise NotImplementedError


def messages(ticket_id: str) -> list[TicketMessage]:
    raise NotImplementedError


def pending(user_id: str) -> list[TicketMessage]:
    raise NotImplementedError


def mark_delivered(message_ids: list[int]) -> None:
    raise NotImplementedError


def is_expired(ticket: Ticket) -> bool:
    raise NotImplementedError


def overdue() -> list[Ticket]:
    raise NotImplementedError


def expire(ticket_id: str, notice: str) -> None:
    raise NotImplementedError


def close(ticket_id: str, note: str, *, closed_by: str, notice: str, model: BaseChatModel | None = None) -> Ticket:
    raise NotImplementedError


def close_by_merchant(ticket_id: str, notice: str) -> Ticket:
    raise NotImplementedError


def history_note(ticket: Ticket) -> str:
    raise NotImplementedError
