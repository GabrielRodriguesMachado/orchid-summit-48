from unittest.mock import call
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from app.api.middleware import RequestMiddleware, validation_error
from app.common import current_request_id


@pytest.fixture
def client(http):
    api = FastAPI()
    api.add_middleware(RequestMiddleware)
    api.add_exception_handler(RequestValidationError, validation_error)

    @api.get("/metrics/requests/{request_id}")
    @api.get("/health")
    @api.get("/metrics/prometheus")
    def read():
        return current_request_id()

    @api.post("/echo")
    def echo(data: dict):
        return data

    @api.get("/failure")
    def fail():
        raise RuntimeError

    return TestClient(api, raise_server_exceptions=False)


def test_req_s00_17_every_response_has_request_id(http, client):
    sensitive = "123.456.789-09"
    responses = [
        client.get("/metrics/requests/" + sensitive),
        client.get("/missing/" + sensitive),
        client.post("/echo", content=b"x" * 16385),
        client.post("/echo", json=1),
        client.get("/health"),
        client.get("/metrics/prometheus"),
    ]
    ids = [r.headers["X-Request-Id"] for r in responses]
    assert len(set(ids)) == 6 and all(UUID(i).version == 4 for i in ids)
    assert [r.status_code for r in responses] == [200, 404, 413, 422, 200, 200]
    assert responses[0].json() == ids[0]
    assert http.trace_request.call_args_list == [call(i, m) for i, m in zip(ids, ["GET", "GET", "POST", "POST"])]
    assert http.set_status.call_args_list == [
        call(200, "/metrics/requests/{request_id}"),
        call(404, None),
        call(413, None),
        call(422, "/echo"),
    ]


def test_req_s00_20_each_response_is_counted_once(http, client):
    client.get("/health")
    client.get("/unknown")
    response = client.get("/failure")
    assert UUID(response.headers["X-Request-Id"]).version == 4
    assert http.observe_http.call_args_list == [call(200), call(404), call(500)]


def check_size(http, client, stream):
    for size in (16385, 16384):
        body = b"{}" + b" " * (size - 2)
        target = http.client if size > 16384 else client
        response = target.post(
            "/chat" if size > 16384 else "/echo",
            content=iter([body[:100], body[100:]]) if stream else body,
            headers={"Content-Type": "application/json"},
        )
        if size > 16384:
            assert response.status_code == 413 and response.json() == {"detail": "Request body too large"}
        else:
            assert response.status_code == 200
        http.verify_token.assert_not_called()


def test_req_s00_18_declared_large_body_gets_413(http, client):
    check_size(http, client, False)


def test_req_s00_18_streamed_large_body_gets_413(http, client):
    check_size(http, client, True)


@pytest.mark.parametrize(
    "payload,field",
    [
        ({"message": "hidden" + "x" * 3995, "user_id": "merchant"}, "body.message"),
        ({"message": "hidden", "user_id": 123456}, "body.user_id"),
        (None, "body.0"),
    ],
)
def test_req_s00_19_validation_error_never_repeats_input(http, payload, field):
    response = (
        http.client.post("/chat", json=payload)
        if payload
        else http.client.post("/chat", content="hidden", headers={"Content-Type": "application/json"})
    )
    assert response.status_code == 422
    assert "hidden" not in response.text and "123456" not in response.text
    (item,) = response.json()["detail"]
    assert item == {"field": field, "error": item["error"]} and item["error"]
