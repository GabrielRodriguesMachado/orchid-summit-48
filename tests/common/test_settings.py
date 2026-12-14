import os
from base64 import urlsafe_b64encode
from dataclasses import fields

import pytest

from app.common import Settings, get_settings


@pytest.fixture(autouse=True)
def clear(monkeypatch):
    get_settings.cache_clear()
    for field in fields(Settings)[3:]:
        monkeypatch.delenv(field.name.upper(), raising=False)
    yield
    get_settings.cache_clear()


@pytest.mark.parametrize("key", ["DATABASE_URL", "PII_ENCRYPTION_KEY", "AUTH_PUBLIC_KEY"])
@pytest.mark.parametrize("empty", [True, False])
def test_req_s00_03_missing_required_setting_names_variable(monkeypatch, key, empty):
    if empty:
        monkeypatch.setenv(key, "")
    else:
        monkeypatch.delenv(key)
    with pytest.raises(ValueError, match=key):
        get_settings()


@pytest.mark.parametrize(
    "key,value",
    [
        ("PII_ENCRYPTION_KEY", "invalid"),
        ("AUTH_PUBLIC_KEY", urlsafe_b64encode(bytes(31)).decode().rstrip("=")),
        ("AUTH_PUBLIC_KEY", "+" * 43),
        ("DATABASE_POOL_SIZE", "-12"),
        ("MODEL_TIMEOUT_SECONDS", "0.00"),
        ("RATE_LIMIT_PER_MINUTE", "none"),
        ("RAG_MIN_RELEVANCE", "1.01"),
        ("HISTORY_MAX_MESSAGES", "3"),
        ("WEB_SEARCH_TIMEOUT_SECONDS", "nan"),
    ],
)
def test_req_s00_04_invalid_setting_names_variable_and_no_value(monkeypatch, key, value):
    with monkeypatch.context() as patch:
        patch.setenv(key, value)
        with pytest.raises(ValueError, match=key) as error:
            get_settings()
    assert value not in str(error.value)
    monkeypatch.setenv("AUTH_PUBLIC_KEY", urlsafe_b64encode(bytes(32)).decode().rstrip("="))
    monkeypatch.setenv("HISTORY_MAX_MESSAGES", "4")
    assert get_settings().history_max_messages == 4


def test_req_s00_05_defaults_apply_without_provider_keys(monkeypatch):
    for key in ("OPENAI_API_KEY", "TAVILY_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    settings = get_settings()
    assert settings is get_settings()
    assert settings == Settings(
        os.environ["PII_ENCRYPTION_KEY"],
        os.environ["AUTH_PUBLIC_KEY"],
        os.environ["DATABASE_URL"],
        40,
        "getnet-support-agents",
        "getnet-support-api",
        60,
        "gpt-6-luna",
        "text-embedding-3-small",
        20,
        30,
        30,
        40,
        24,
        24,
        15,
        5,
        0.50,
        30.0,
        10.0,
        "",
        "",
    )


def test_req_s00_60_settings_repr_hides_secrets(monkeypatch):
    for name in ("METRICS_TOKEN", "DATABASE_URL"):
        monkeypatch.setenv(name, "hidden-" + name)
    settings = get_settings()
    assert settings.chat_model in repr(settings)
    for value in (settings.metrics_token, settings.database_url, settings.pii_encryption_key):
        assert value not in repr(settings)
