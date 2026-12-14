from datetime import date

import pytest

from app.personality import voice


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(voice, "local_today", lambda: date(2026, 12, 10))
