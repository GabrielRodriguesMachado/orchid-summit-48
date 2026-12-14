import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from langchain_core.messages import AIMessage

from evaluation import inputs, judges, requests, run


@pytest.fixture
def fake(tmp_path, monkeypatch, scripted_model):
    verdict = dict(grounded=True, unsupported=[], facts=[], language="en")
    model = scripted_model([AIMessage(content=json.dumps(verdict))] * 100)
    client = Mock()
    state = SimpleNamespace(
        client=client,
        model=model,
        verdict=verdict,
        health=200,
        reset=204,
        trace=200,
        operator=201,
        items=[],
        responses=[],
        log=[],
        out=tmp_path / "results",
    )

    def request(method, path, headers=None, json=None):
        state.log.append((method, path, (headers or {}).get("Authorization"), json))
        if path == "/health":
            return httpx.Response(state.health)
        if path == "/admin/erasures":
            return httpx.Response(state.reset)
        if path == "/chat":
            if state.responses:
                return state.responses.pop(0)
            return httpx.Response(200, json=dict(response="OK", agents=[], request_id="r", sources=["page"]))
        if path.endswith("/trace"):
            return httpx.Response(state.trace, json={"items": state.items})
        if path.startswith("/metrics"):
            return httpx.Response(
                200,
                json=dict(
                    route="general", kind="chat", steps={"agent": {"models": ["b", "a"]}}, latency_ms=10, cost_usd=0.001
                ),
            )
        return httpx.Response(
            state.operator if path.endswith("/messages") else 200, json={"summary": "private", "briefing": "private"}
        )

    client.post.side_effect = lambda *a, **k: request("POST", *a, **k)
    client.get.side_effect = lambda *a, **k: request("GET", *a, **k)
    factory = Mock()
    factory.return_value.__enter__ = Mock(return_value=client)
    factory.return_value.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(run.httpx, "Client", factory)
    monkeypatch.setattr(requests, "issue_token", lambda subject, role, key: role + "-" + subject)
    monkeypatch.setattr(run.subprocess, "check_output", lambda *a, **k: "abcdef1234\n")
    monkeypatch.setattr(judges, "models", lambda: (model, None))
    monkeypatch.setattr(run, "search", Mock(return_value=SimpleNamespace(chunks=[])))
    monkeypatch.setattr(run, "ROOT", tmp_path)

    def write(name, *rows):
        (tmp_path / (name + ".jsonl")).write_text("".join(json.dumps(row) + "\n" for row in rows))

    state.write = write
    for name in inputs.FILES:
        write(name)
    state.step = {"merchant": "Hi", "expect": {"routes": ["general"]}}
    state.chat = dict(id="chat", profile="cliente1988", steps=[state.step])
    state.case = dict(state.chat, id="case", group="product")
    state.item = dict(
        id="test",
        today="2026-01-01",
        messages=["Hi"],
        answer="OK",
        sources=[],
        facts=[],
        expected=dict(grounded=True, facts=[]),
    )
    write("cases", state.case)
    write("conversations", state.chat)
    write("judge_selftest", state.item)
    write("retrieval", dict(query="q", expected=[], kind="unrelated"))
    state.read = lambda name: json.loads((state.out / (name + ".json")).read_text())
    return state
