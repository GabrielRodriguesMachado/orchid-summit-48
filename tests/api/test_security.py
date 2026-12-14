from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api import security
from app.common import Principal


@pytest.mark.parametrize("header", [None, "Basic other", "Bearer invalid", "Bearer "])
def test_req_s00_21_bad_token_gets_401(http, header):
    http.verify_token.side_effect = security.auth.InvalidToken
    http.client.headers.pop("Authorization")
    response = http.client.get("/chat/pending", headers={"Authorization": header} if header else {})
    assert response.status_code == 401 and response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json() == {"detail": "Invalid or missing token"}
    assert http.verify_token.call_count == int(header == "Bearer invalid")


def test_req_s00_22_role_outside_route_gets_403(http):
    api = FastAPI()

    @api.get("/")
    def protected(principal: Annotated[Principal, Depends(security.require_role("operator", "admin"))]):
        return principal

    client = TestClient(api, headers={"Authorization": "Bearer test"})
    response = client.get("/")
    assert response.status_code == 403 and response.json() == {"detail": "Role not allowed"}
    http.verify_token.return_value = Principal("subject", "admin")
    assert client.get("/").json() == {"subject": "subject", "role": "admin"}
    http.verify_token.assert_called_with("test")
