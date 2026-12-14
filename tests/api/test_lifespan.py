from unittest.mock import Mock, call

import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture
def lifecycle(monkeypatch):
    calls = Mock()
    for module, name in [
        (main, "configure_logging"),
        (main, "get_settings"),
        (main, "close_pool"),
        (main.tracing, "setup"),
        (main.tracing, "close"),
        (main.graph, "setup"),
        (main.graph, "close"),
        (main.gate, "close"),
        (main.supervisor, "model_name"),
        (main, "logger"),
    ]:
        monkeypatch.setattr(module, name, getattr(calls, module.__name__.split(".")[-1] + "_" + name))
    calls.supervisor_model_name.return_value = "supervisor"
    return calls


@pytest.mark.parametrize("token", ["", "set"])
def test_req_s00_41_start_checks_keys_and_sets_up_graph(lifecycle, monkeypatch, token):
    lifecycle.main_get_settings.return_value.metrics_token = token
    with TestClient(main.app):
        expected = [
            call.main_configure_logging(),
            call.main_get_settings(),
            call.tracing_setup(),
            call.graph_setup(),
            call.supervisor_model_name(),
            call.main_logger.info("application_started", extra={"supervisor_model": "supervisor"}),
        ]
        if not token:
            expected.append(call.main_logger.warning("metrics_token_missing"))
        assert lifecycle.mock_calls == expected
    for key in ("TAVILY_API_KEY", "OPENAI_API_KEY"):
        lifecycle.reset_mock()
        with monkeypatch.context() as patch:
            patch.delenv(key)
            with pytest.raises(ValueError, match=key), TestClient(main.app):
                pass
        assert lifecycle.mock_calls == expected[:3]


def test_req_s00_42_shutdown_closes_pools(lifecycle):
    with TestClient(main.app):
        lifecycle.reset_mock()
    assert lifecycle.mock_calls == [call.graph_close(), call.gate_close(), call.tracing_close(), call.main_close_pool()]
