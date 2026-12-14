import re
from base64 import urlsafe_b64decode
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.auth import InvalidToken, issue_token, new_key_pair, tokens, verify_token
from app.common import Principal, get_settings


@pytest.fixture
def keys(monkeypatch):
    private, public = new_key_pair()
    settings = replace(get_settings(), auth_public_key=public, auth_issuer="issuer", auth_audience="audience")
    monkeypatch.setattr(tokens, "get_settings", lambda: settings)
    return private, public


@pytest.mark.parametrize("minutes", [60, 7])
def test_req_s11_01_claims_have_issuer_audience_and_lifetime(keys, monkeypatch, minutes):
    settings = replace(tokens.get_settings(), auth_token_minutes=minutes)
    monkeypatch.setattr(tokens, "get_settings", lambda: settings)
    start = int(datetime.now(UTC).timestamp())
    token = issue_token("caller", "operator", keys[0])
    claims = jwt.decode(token, options={"verify_signature": False})
    assert start <= claims["iat"] <= int(datetime.now(UTC).timestamp())
    assert claims == {
        "iss": "issuer",
        "aud": "audience",
        "sub": "caller",
        "role": "operator",
        "iat": claims["iat"],
        "exp": claims["iat"] + minutes * 60,
    }


@pytest.mark.parametrize("role", ["merchant", "operator", "analyst", "admin"])
def test_req_s11_02_token_round_trip_for_each_role(keys, role):
    token = issue_token("caller", role, keys[0])
    assert jwt.get_unverified_header(token)["alg"] == "EdDSA"
    assert verify_token(token) == Principal("caller", role)


LIBRARY_ERRORS = [
    ({"exp": 1}, "ExpiredSignatureError"),
    ("other key", "InvalidSignatureError"),
    ("missing role", "MissingRequiredClaimError"),
    ("missing aud", "MissingRequiredClaimError"),
    ("missing iss", "MissingRequiredClaimError"),
    ("missing sub", "MissingRequiredClaimError"),
    ("missing exp", "MissingRequiredClaimError"),
    ({"aud": "other"}, "InvalidAudienceError"),
    ({"iss": "other"}, "InvalidIssuerError"),
    ({"sub": 1}, "InvalidSubjectError"),
    ("malformed", "DecodeError"),
    ("none", "InvalidAlgorithmError"),
    ("HS256", "InvalidAlgorithmError"),
]
CLAIM_ERRORS = [
    ({"role": "root"}, "Invalid role"),
    ({"role": 1}, "Invalid role"),
    ({"sub": ""}, "Invalid subject"),
    ({"sub": "  "}, "Invalid subject"),
]


def invalid_token(keys, case):
    private, public = keys
    if case == "malformed":
        return "abc.def"
    if case == "other key":
        return issue_token("caller", "admin", new_key_pair()[0])
    claims = jwt.decode(issue_token("caller", "admin", private), options={"verify_signature": False})
    if case == "none":
        return jwt.encode(claims, None, algorithm="none")
    if case == "HS256":
        return jwt.encode(claims, public, algorithm="HS256")
    if isinstance(case, dict):
        claims.update(case)
    else:
        del claims[case.removeprefix("missing ")]
    key = Ed25519PrivateKey.from_private_bytes(urlsafe_b64decode(private + "="))
    return jwt.encode(claims, key, algorithm="EdDSA")


@pytest.mark.parametrize("case, message", LIBRARY_ERRORS)
def test_req_s11_03_invalid_tokens_raise(keys, case, message):
    token = invalid_token(keys, case)
    with pytest.raises(InvalidToken) as error:
        verify_token(token)
    assert str(error.value) == message


@pytest.mark.parametrize("case, message", CLAIM_ERRORS)
def test_req_s11_04_unknown_role_or_blank_subject_raises(keys, case, message):
    token = invalid_token(keys, case)
    with pytest.raises(InvalidToken) as error:
        verify_token(token)
    assert str(error.value) == message


@pytest.mark.parametrize("case", [case for case, _ in LIBRARY_ERRORS + CLAIM_ERRORS])
def test_req_s11_05_error_message_hides_token_and_keys(keys, case):
    token = invalid_token(keys, case)
    with pytest.raises(InvalidToken) as error:
        verify_token(token)
    assert all(value not in str(error.value) for value in (token, *keys, "root"))


def test_req_s11_08_new_key_pair(keys, monkeypatch):
    second = new_key_pair()
    assert len(set(keys + second)) == 4
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{43}", key) for key in keys + second)
    token = issue_token("caller", "admin", keys[0])
    assert verify_token(token) == Principal("caller", "admin")
    settings = replace(tokens.get_settings(), auth_public_key=second[1])
    monkeypatch.setattr(tokens, "get_settings", lambda: settings)
    with pytest.raises(InvalidToken, match="InvalidSignatureError"):
        verify_token(token)


def test_req_s11_09_invalid_private_key_text(keys):
    private = keys[0]
    for text in ("abc", private + "a", private[:-1] + "!"):
        with pytest.raises(ValueError) as error:
            issue_token("caller", "admin", text)
        assert str(error.value) == "AUTH_PRIVATE_KEY is not an Ed25519 private key"
        assert text not in str(error.value)


def test_req_s11_10_package_reads_no_private_key():
    def allowed(source):
        return "environ" not in source and "AUTH_PRIVATE_KEY" not in source.replace(
            "AUTH_PRIVATE_KEY is not an Ed25519 private key", ""
        )

    for path in Path(tokens.__file__).parent.rglob("*.py"):
        assert allowed(path.read_text())
    assert not allowed('os.environ["AUTH_PRIVATE_KEY"]')
    assert not allowed('getenv("AUTH_PRIVATE_KEY")')
