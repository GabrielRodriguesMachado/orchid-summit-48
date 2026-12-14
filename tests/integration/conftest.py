import os
import time

import httpx
import pytest

from tests.integration.checks import erase


@pytest.fixture(scope="session")
def client():
    with httpx.Client(base_url=os.getenv("APP_URL", "http://localhost:8000"), timeout=120) as session:
        deadline = time.monotonic() + 120
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                if session.get("/health", timeout=remaining).status_code == 200 and time.monotonic() <= deadline:
                    break
            except httpx.TransportError:
                pass
            time.sleep(max(0, min(1, deadline - time.monotonic())))
        else:
            pytest.fail("Stack unavailable. Run docker compose up --build --wait")
        yield session


@pytest.fixture(autouse=True)
def clean_merchants(client):
    for user in ("cliente1988", "cliente2024"):
        erase(client, user)
