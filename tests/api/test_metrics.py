from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, call

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from prometheus_client import CONTENT_TYPE_LATEST

from app import pii
from app.api import metrics
from app.common import Principal


@pytest.fixture
def analyst(http, monkeypatch):
    http.verify_token.return_value = Principal("reader", "analyst")
    http.request.return_value = {"conversation_id": "session"}
    http.conversation.return_value = {"requests": []}
    http.summary.return_value = {"totals": {}}
    http.trace.return_value = [{"tool": "lookup", "content": "[MASKED]", "artifact": None}]
    for name in ("request", "conversation", "summary"):
        monkeypatch.setattr(metrics.metrics, name, getattr(http, name))
    monkeypatch.setattr(metrics.auth, "audit", http.audit)
    monkeypatch.setattr(metrics.graph, "trace", http.trace)
    monkeypatch.setattr(pii, "restore", http.restore)
    return http


@pytest.mark.parametrize(
    ("path", "function"),
    [
        ("requests/id", "request"),
        ("requests/id/trace", "trace"),
        ("conversations/session", "conversation"),
        ("summary", "summary"),
    ],
)
def test_req_s14_16_routes_need_analyst(analyst, path, function):
    url = "/metrics/" + path
    result = getattr(analyst, function)
    for role in ("merchant", "operator", "admin"):
        analyst.verify_token.return_value = Principal("caller", role)
        assert analyst.client.get(url).status_code == 403
    result.assert_not_called()
    analyst.verify_token.return_value = Principal("reader", "analyst")
    response = analyst.client.get(url)
    assert response.status_code == 200
    if function == "trace":
        assert response.json() == {"request_id": "id", "items": result.return_value}
        result = analyst.request
    else:
        assert response.json() == result.return_value
    result.return_value = None
    response = analyst.client.get(url)
    assert response.status_code == 404
    assert response.json() == {"detail": "Not found"}


def test_req_s14_17_trace_is_audited_and_not_restored(analyst):
    url = "/metrics/requests/id/trace"
    response = analyst.client.get(url)
    assert response.json() == {"request_id": "id", "items": analyst.trace.return_value}
    assert [c for c in analyst.mock_calls if c[0] in ("request", "audit", "trace")] == [
        call.request("id"),
        call.audit("reader", "analyst", "trace_read", "id"),
        call.trace("session", "id"),
    ]
    analyst.restore.assert_not_called()
    analyst.reset_mock()
    analyst.request.return_value = None
    assert analyst.client.get(url).status_code == 404
    analyst.audit.assert_not_called()
    analyst.trace.assert_not_called()
    analyst.restore.assert_not_called()


def test_req_s14_18_summary_defaults_to_last_24_hours(analyst):
    url = "/metrics/summary"
    day = timedelta(hours=24)
    before = datetime.now(UTC)
    assert analyst.client.get(url).status_code == 200
    start, end = analyst.summary.call_args.args
    assert before <= end <= datetime.now(UTC)
    assert end - start == day
    instant = datetime(2020, 1, 1, tzinfo=UTC)
    assert analyst.client.get(url, params={"end": instant.isoformat()}).status_code == 200
    analyst.summary.assert_called_with(instant - day, instant)
    before = datetime.now(UTC)
    assert analyst.client.get(url, params={"start": instant.isoformat()}).status_code == 200
    start, end = analyst.summary.call_args.args
    assert start == instant
    assert before <= end <= datetime.now(UTC)


def test_req_s14_19_prometheus_token(http, monkeypatch):
    url = "/metrics/prometheus"
    del http.client.headers["Authorization"]
    settings = Mock(metrics_token="")
    monkeypatch.setattr(metrics, "get_settings", lambda: settings)
    response = http.client.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"] == CONTENT_TYPE_LATEST
    assert "getnet_http_responses_total" in response.text
    settings.metrics_token = "test-value"
    now = datetime.now(UTC)
    token = jwt.encode(
        dict(
            iss="getnet-support-agents",
            aud="getnet-support-api",
            sub="reader",
            role="analyst",
            iat=now,
            exp=now + timedelta(hours=1),
        ),
        Ed25519PrivateKey.generate(),
        algorithm="EdDSA",
    )
    http.verify_token.return_value = Principal("reader", "analyst")
    for headers in (
        {},
        {"Authorization": "Bearer wrong"},
        {"Authorization": f"Bearer {token}"},
        {"Authorization": "Basic test-value"},
    ):
        response = http.client.get(url, headers=headers)
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.json() == {"detail": "Invalid or missing token"}
    assert http.client.get(url, headers={"Authorization": "Bearer test-value"}).status_code == 200
    http.verify_token.assert_not_called()
