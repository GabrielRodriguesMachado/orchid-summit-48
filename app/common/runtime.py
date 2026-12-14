import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from langchain_core.tools import ToolException

TOOL_FAILED = "TOOL FAILED: {tool} is unavailable now. No data was read."
TIMEZONE = "America/Sao_Paulo"
TIMEZONE_LABEL = "Brasília time (America/Sao_Paulo)"
_request_id = ContextVar[str | None]("request_id", default=None)
_standard = vars(logging.makeLogRecord({})).keys() | {"message", "asctime"}
_prompts: set[str] = set()
_phrases: set[tuple[str, ...]] = set()


class _Formatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {k: v for k, v in vars(record).items() if k not in _standard}
        data.update(
            timestamp=datetime.fromtimestamp(record.created, UTC).isoformat(),
            level=record.levelname,
            logger=record.name,
            event=record.getMessage(),
            request_id=current_request_id() or data.get("request_id"),
        )
        return json.dumps(data, default=str)


def configure_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_Formatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


@contextmanager
def request_scope(request_id: str) -> Iterator[None]:
    token = _request_id.set(request_id)
    try:
        yield
    finally:
        _request_id.reset(token)


def current_request_id() -> str | None:
    return _request_id.get()


def local_now() -> datetime:
    return datetime.now(ZoneInfo(TIMEZONE))


def local_today() -> date:
    return local_now().date()


def _windows(text: str) -> Iterator[tuple[str, ...]]:
    words = text.casefold().split()
    for i in range(len(words) - 11):
        yield tuple(words[i : i + 12])


def guard_prompt(prompt: str) -> str:
    if prompt not in _prompts:
        _phrases.update(_windows(prompt))
        _prompts.add(prompt)
    return prompt


def leaked(text: str) -> bool:
    return any(phrase in _phrases for phrase in _windows(text))


def tool_failure(tool: str, error: Exception, request_id: str) -> ToolException:
    with request_scope(current_request_id() or request_id):
        get_logger(__name__).warning("tool_failed", extra={"tool": tool, "error_type": type(error).__name__})
    return ToolException(TOOL_FAILED.format(tool=tool))
