from contextlib import nullcontext
from unittest.mock import Mock

from app.api import health


def test_req_s00_40_health_reports_database(http, monkeypatch):
    db = Mock()
    monkeypatch.setattr(health, "connection", lambda: nullcontext(db))
    response = http.client.get("/health")
    assert response.status_code == 200 and response.json() == {"status": "ok", "checks": {"database": "ok"}}
    db.execute.assert_called_once_with("SELECT 1")
    db.execute.side_effect = RuntimeError("hidden")
    response = http.client.get("/health")
    assert response.status_code == 503 and response.json() == {"status": "unavailable", "checks": {"database": "error"}}
    http.verify_token.assert_not_called()
