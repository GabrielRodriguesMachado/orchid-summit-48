import os
from base64 import urlsafe_b64encode
from contextlib import nullcontext
from unittest.mock import Mock
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage
from pydantic import Field

from app.api import middleware, security
from app.common import Principal
from app.main import app

os.environ["LANGSMITH_TRACING"] = "false"
os.environ.setdefault("OPENAI_API_KEY", "placeholder")
os.environ.setdefault("TAVILY_API_KEY", "placeholder")
os.environ.setdefault("PII_ENCRYPTION_KEY", Fernet.generate_key().decode())
private = Ed25519PrivateKey.generate()
os.environ.setdefault("AUTH_PRIVATE_KEY", urlsafe_b64encode(private.private_bytes_raw()).decode().rstrip("="))
os.environ.setdefault(
    "AUTH_PUBLIC_KEY", urlsafe_b64encode(private.public_key().public_bytes_raw()).decode().rstrip("=")
)
os.environ.setdefault("DATABASE_URL", "postgresql://getnet:getnet@localhost:5433/getnet")


def pytest_addoption(parser):
    parser.addoption("--all-specs", action="store_true")


class ScriptedModel(GenericFakeChatModel):
    calls: list[list[BaseMessage]] = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, **kwargs):
        self.calls.append(list(messages))
        return super()._generate(messages, **kwargs)


@pytest.fixture
def scripted_model():
    def build(messages: list[AIMessage]):
        return ScriptedModel(messages=iter(messages))

    return build


@pytest.fixture
def unique_user_id():
    return f"test-{uuid4()}"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def http(monkeypatch):

    calls = Mock()
    calls.trace_request.return_value = nullcontext()
    calls.verify_token.return_value = Principal("merchant", "merchant")
    monkeypatch.setattr(middleware.tracing, "trace_request", calls.trace_request)
    monkeypatch.setattr(middleware.tracing, "set_status", calls.set_status)
    monkeypatch.setattr(middleware.metrics, "observe_http", calls.observe_http)
    monkeypatch.setattr(security.auth, "verify_token", calls.verify_token)
    calls.client = TestClient(app, headers={"Authorization": "Bearer test"})
    return calls
