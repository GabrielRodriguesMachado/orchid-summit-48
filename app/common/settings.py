import base64
import math
import os
import re
from dataclasses import MISSING, dataclass, field, fields
from functools import cache

from cryptography.fernet import Fernet


@dataclass(frozen=True)
class Settings:
    pii_encryption_key: str = field(repr=False)
    auth_public_key: str
    database_url: str = field(repr=False)
    database_pool_size: int = 40
    auth_issuer: str = "getnet-support-agents"
    auth_audience: str = "getnet-support-api"
    auth_token_minutes: int = 60
    chat_model: str = "gpt-6-luna"
    embedding_model: str = "text-embedding-3-small"
    history_max_messages: int = 20
    rate_limit_per_minute: int = 30
    turn_wait_seconds: int = 30
    request_deadline_seconds: int = 40
    conversation_idle_hours: int = 24
    ticket_expiry_hours: int = 24
    action_expiry_minutes: int = 15
    rag_top_k: int = 5
    rag_min_relevance: float = 0.50
    model_timeout_seconds: float = 30
    web_search_timeout_seconds: float = 10
    metrics_token: str = field(default="", repr=False)
    otel_exporter_otlp_endpoint: str = ""


@cache
def get_settings() -> Settings:
    values = {}
    for item in fields(Settings):
        name = item.name.upper()
        value = os.getenv(name)
        if item.default is MISSING and not value:
            raise ValueError(f"{name} is required")
        if value is None:
            continue
        if item.type in (int, float):
            try:
                number = item.type(value)
            except ValueError:
                raise ValueError(f"{name} must be a positive {item.type.__name__}") from None
            if number <= 0 or (isinstance(number, float) and not math.isfinite(number)):
                raise ValueError(f"{name} must be above zero and finite")
            values[item.name] = number
        else:
            values[item.name] = value
    settings = Settings(**values)
    try:
        Fernet(settings.pii_encryption_key)
    except ValueError:
        raise ValueError("PII_ENCRYPTION_KEY must be a Fernet key") from None
    public = settings.auth_public_key
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", public) or len(base64.urlsafe_b64decode(public + "=")) != 32:
        raise ValueError("AUTH_PUBLIC_KEY must encode 32 bytes in unpadded URL-safe base64")
    if settings.history_max_messages < 4:
        raise ValueError("HISTORY_MAX_MESSAGES must be at least 4")
    if settings.rag_min_relevance > 1:
        raise ValueError("RAG_MIN_RELEVANCE must be at most 1")
    return settings
