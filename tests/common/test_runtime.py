import contextvars
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import patch

from langchain_core.tools import ToolException

from app.common import runtime


@contextmanager
def configured_logs():
    with patch.object(logging.root, "handlers", []), patch.object(logging.root, "level", logging.WARNING):
        runtime.configure_logging()
        yield


@configured_logs()
def test_req_s00_12_log_line_has_request_id(capsys):
    log = runtime.get_logger("example")
    log.debug("ignored")
    with runtime.request_scope("bound"):
        log.info("event", extra={"request_id": "other", "count": 2})
    log.warning("warning", extra={"request_id": "other"})
    log.error("error")
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [d["request_id"] for d in lines] == ["bound", "other", None]
    assert lines[0]["timestamp"] and lines[0]["count"] == 2
    assert (lines[0]["level"], lines[0]["logger"], lines[0]["event"]) == ("INFO", "example", "event")


def test_req_s00_13_request_scope_binds_and_restores():
    with runtime.request_scope("bound"), ThreadPoolExecutor(1) as workers:
        assert runtime.current_request_id() == "bound"
        assert workers.submit(contextvars.copy_context().run, runtime.current_request_id).result() == "bound"
    assert runtime.current_request_id() is None


def test_req_s00_14_local_today_follows_timezone(monkeypatch):
    assert runtime.TIMEZONE == "America/Sao_Paulo"
    monkeypatch.setattr(runtime, "TIMEZONE", "Pacific/Kiritimati")
    today = runtime.local_today()
    monkeypatch.setattr(runtime, "TIMEZONE", "Pacific/Pago_Pago")
    assert today > runtime.local_today()


def test_req_s00_15_guard_prompt_keeps_prompt_and_leak_is_detected():
    words = [f"Word{i}" for i in range(14)]
    prompt = " ".join(words)
    assert runtime.guard_prompt(prompt) == prompt
    assert runtime.leaked("\n ".join(words[1:13]).upper())
    assert not runtime.leaked(" ".join(words[:11]))
    assert not runtime.leaked(" ".join(reversed(words)))
    assert not runtime.leaked(" ".join(f"Unkept{i}" for i in range(12)))


@configured_logs()
def test_req_s00_16_tool_failure_hides_error_message(capsys):
    error = runtime.tool_failure("search_web", RuntimeError("secret detail"), "request-1")
    assert isinstance(error, ToolException)
    assert str(error) == "TOOL FAILED: search_web is unavailable now. No data was read."
    line = capsys.readouterr().out
    assert "secret detail" not in line
    record = json.loads(line)
    assert record["event"] == "tool_failed" and record["level"] == "WARNING"
    assert record["tool"] == "search_web" and record["error_type"] == "RuntimeError"
    assert record["request_id"] == "request-1"
