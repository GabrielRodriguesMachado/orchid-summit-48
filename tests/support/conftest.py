from unittest.mock import Mock

import pytest

from app import accounts, actions, handoff
from app.common import RequestContext


@pytest.fixture
def context():
    return RequestContext("private-user", "request", "private-conversation")


@pytest.fixture
def fakes(monkeypatch):
    calls = Mock()
    for package, names in [
        (
            accounts,
            [
                "receivables_schedule",
                "recent_transactions",
                "transaction_totals",
                "terminal_status",
                "service_requests",
            ],
        ),
        (handoff, ["tickets_of"]),
        (actions, ["propose"]),
    ]:
        for name in names:
            fake = getattr(calls, name)
            fake.return_value = actions.PROPOSED if name == "propose" else []
            monkeypatch.setattr(package, name, fake)
    return calls
