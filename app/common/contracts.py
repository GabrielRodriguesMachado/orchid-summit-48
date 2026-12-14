from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from langchain_core.messages import BaseMessage
from pydantic import BaseModel, StringConstraints

AgentName = Literal["knowledge", "support", "escalation"]
Route = Literal[
    "knowledge",
    "general",
    "support",
    "support_knowledge",
    "escalation",
    "smalltalk",
    "off_topic",
    "clarify",
    "confirm_action",
    "decline_action",
]
Guardrail = Literal["unsafe", "manipulation", "other_account"]
Role = Literal["merchant", "operator", "analyst", "admin"]
NextStep = Literal["answer", "revise", "knowledge", "support", "escalate", "replan"]
Language = Literal["pt", "en", "es"]
FixedKind = Literal[
    "refusal",
    "redirect",
    "unconfirmed",
    "handoff_offer",
    "clarify",
    "partial_answer",
    "handoff_opened",
    "handoff_ack",
    "handoff_closed",
    "ticket_expired",
    "action_proposed",
    "action_done",
    "action_declined",
    "action_expired",
]
TicketStatus = Literal["open", "closed"]
TicketTrigger = Literal["merchant_request", "supervisor"]
MessageAuthor = Literal["merchant", "operator", "agent"]
Attendant = Literal["agent", "human"]
ActionKind = Literal["technical_visit"]
AuditAction = Literal["ticket_read", "trace_read", "merchant_erased", "action_executed"]
MetricsKind = Literal["chat", "human_service", "handoff_summary"]
Outcome = Literal["ok", "error"]
MetricsEvent = Literal[
    "refused",
    "escalated",
    "repaired",
    "unconfirmed",
    "supervisor_failure",
    "verdict_answer",
    "verdict_revise",
    "verdict_knowledge",
    "verdict_support",
    "verdict_escalate",
    "verdict_replan",
    "replanned",
    "clarified",
    "partial_answer",
    "handoff_offered",
    "handoff_left",
    "router_fallback",
]


class ChatRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    user_id: str


class ChatResponse(BaseModel):
    response: str
    agents: list[AgentName]
    sources: list[str]
    ticket_id: str | None
    request_id: str
    attended_by: Attendant


@dataclass(frozen=True)
class Principal:
    subject: str
    role: Role


@dataclass(frozen=True)
class ServiceEvent:
    kind: Literal["merchant_message", "operator_message", "merchant_close", "operator_close", "expiry"]
    ticket_id: str
    text: str = ""
    operator_id: str = ""
    notice: str = ""


@dataclass(frozen=True)
class RequestContext:
    user_id: str
    request_id: str
    conversation_id: str
    service_event: ServiceEvent | None = None


@dataclass(frozen=True)
class RouterDecision:
    route: Route | None
    route_confidence: float | None
    guardrails: dict[Guardrail, float]
    blocked: bool
    model: str | None
    input_tokens: int
    output_tokens: int
    human: bool = False


@dataclass(frozen=True)
class SupervisorVerdict:
    next: NextStep
    reason: str
    supported: bool = False
    route: Route | None = None


@dataclass(frozen=True)
class AgentResult:
    draft: str
    agents: list[AgentName]
    sources: list[str]
    ticket_id: str | None
    messages: list[BaseMessage]


@dataclass(frozen=True)
class GraphResult:
    response: str
    agents: list[AgentName]
    sources: list[str]
    ticket_id: str | None


@dataclass(frozen=True)
class Chunk:
    text: str
    url: str
    title: str
    collected_at: date


@dataclass(frozen=True)
class ModelUsage:
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int


@dataclass(frozen=True)
class SearchResult:
    chunks: list[Chunk]
    usage: list[ModelUsage]


@dataclass(frozen=True)
class TicketBrief:
    trigger: TicketTrigger
    reason: str
    route: Route
    agents: list[AgentName]
    language: Language


@dataclass(frozen=True)
class Ticket:
    ticket_id: str
    user_id: str
    conversation_id: str
    status: TicketStatus
    brief: TicketBrief
    opened_at: datetime
    closed_at: datetime | None
    summary: str | None
    closed_by: str | None
    briefing: str | None = None


@dataclass(frozen=True)
class TicketMessage:
    message_id: int
    ticket_id: str
    author: MessageAuthor
    text: str
    created_at: datetime
    operator_id: str | None


@dataclass(frozen=True)
class Receivable:
    sale_date: date
    expected_deposit_date: date
    amount: Decimal
    status: Literal["scheduled", "paid"]
    gross_amount: Decimal | None = None
    fees: Decimal | None = None


@dataclass(frozen=True)
class Transaction:
    transaction_id: str
    created_at: datetime
    amount: Decimal
    payment_method: Literal["credit", "debit", "pix"]
    status: Literal["approved", "declined"]
    error_code: str | None
    card_last4: str | None


@dataclass(frozen=True)
class Terminal:
    terminal_id: str
    model: str
    connection_status: Literal["online", "offline"]
    last_seen_at: datetime


@dataclass(frozen=True)
class TransactionTotal:
    local_date: date
    status: Literal["approved", "declined"]
    transactions: int
    total: Decimal


@dataclass(frozen=True)
class PendingAction:
    action_id: str
    user_id: str
    kind: ActionKind
    reason: str
    request_id: str
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class ServiceRequest:
    protocol: str
    user_id: str
    kind: ActionKind
    reason: str
    status: Literal["requested"]
    created_at: datetime


PLANS: dict[Route, list[AgentName]] = {
    "knowledge": ["knowledge"],
    "general": ["knowledge"],
    "support": ["support"],
    "support_knowledge": ["support", "knowledge"],
    "escalation": ["escalation"],
    "smalltalk": [],
    "off_topic": [],
    "clarify": [],
    "confirm_action": [],
    "decline_action": [],
}
