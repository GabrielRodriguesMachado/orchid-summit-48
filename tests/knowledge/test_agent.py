import json
import logging
from datetime import date, datetime
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock, call

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import ToolException

from app.common import TOOL_FAILED, Chunk, ModelUsage, RequestContext, SearchResult
from app.knowledge import agent, run
from app.knowledge.prompts import AFTER_SUPPORT, NO_PASSAGE, SYSTEM_PROMPT, WEB_RULE

KB = "search_knowledge_base"
WEB = "search_web"
CONTEXT = RequestContext("user", "request", "conversation")
DAY = date(2026, 1, 2)
CHUNKS = [
    Chunk("Alô 0800 000 0000", "a", "First", DAY),
    Chunk("Two", "b", "Second", DAY),
    Chunk("Three", "c", "Third", DAY),
]
SITES = [{"url": "x", "title": "X", "content": "15°C"}, {"url": "y", "title": "Y", "content": "22°C"}]


def digest(url, text):
    return sha256((url + text).encode()).hexdigest()[:6]


A, B, C = [digest(c.url, c.text) for c in CHUNKS]


def script(*tools, answer="Final"):
    return [
        AIMessage("", tool_calls=[{"id": str(i), "name": name, "args": {"query": f"query-{i}"}}])
        for i, name in enumerate(tools)
    ] + [AIMessage(answer)]


@pytest.fixture
def fake(monkeypatch):
    f = Mock()
    f.search.return_value = SearchResult(CHUNKS, [])
    f.redact.side_effect = lambda text: text
    f.http.return_value = httpx.Response(200, json={"results": SITES})
    f.client.side_effect = lambda: httpx.Client(transport=httpx.MockTransport(f.http))
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    monkeypatch.setattr(agent, "search", f.search)
    monkeypatch.setattr(agent, "redact", f.redact)
    monkeypatch.setattr(agent, "add_model_usage", f.usage)
    monkeypatch.setattr(agent, "_web_client", f.client)
    monkeypatch.setattr(agent, "local_now", lambda: datetime(2026, 1, 2, 23, 45))
    monkeypatch.setattr(agent, "local_today", lambda: DAY)
    return f


@pytest.fixture
def ask(fake, scripted_model):
    def invoke(*tools, answer="Final", history=()):
        model = scripted_model(script(*tools, answer=answer))
        result = run("Question", history, CONTEXT, model=model)
        assert result.messages[-1].text == result.draft
        return result

    return invoke


def test_req_s04_01_system_prompt_is_guarded_and_has_local_date(fake, scripted_model, monkeypatch):
    error = ConnectionError()
    fake.search.side_effect = error
    failure = Mock(return_value=ToolException("failed"))
    monkeypatch.setattr(agent, "tool_failure", failure)
    monkeypatch.setattr(agent, "guard_prompt", lambda text: "guard " + text)
    model = scripted_model(script(KB))
    run("Question", [], CONTEXT, model=model)
    assert model.calls[0][0].text == "guard " + SYSTEM_PROMPT.format(today="2026-01-02")
    failure.assert_called_once_with(KB, error, CONTEXT.request_id)


@pytest.mark.parametrize("web", [True, False])
def test_req_s04_02_web_false_removes_web_search(fake, scripted_model, web):
    model = scripted_model(script(WEB))
    result = run("Question", [], CONTEXT, model=model, web=web)
    assert SYSTEM_PROMPT.splitlines().count(WEB_RULE) == 1
    expected = SYSTEM_PROMPT if web else SYSTEM_PROMPT.replace(WEB_RULE + "\n", "")
    assert model.calls[0][0].text == expected.format(today=DAY.isoformat())
    assert result.messages[1].status == ("success" if web else "error")
    assert fake.http.call_count == int(web)


@pytest.mark.parametrize("findings", [None, "Offline"])
def test_req_s04_03_findings_wrap_the_message(scripted_model, findings):
    history = [HumanMessage("Earlier"), AIMessage("Reply")]
    model = scripted_model(script())
    run("Question", history, CONTEXT, model=model, findings=findings)
    expected = AFTER_SUPPORT.format(message="Question", findings=findings) if findings else "Question"
    assert [m.text for m in model.calls[0][1:]] == ["Earlier", "Reply", expected]
    assert history == [HumanMessage("Earlier"), AIMessage("Reply")]


def test_req_s04_04_default_model_and_model_error(monkeypatch, scripted_model):
    factory = Mock(return_value=scripted_model(script()))
    monkeypatch.setattr(agent, "ChatOpenAI", factory)
    monkeypatch.setattr(agent, "get_settings", lambda: SimpleNamespace(chat_model="chat", model_timeout_seconds=2))
    run("Question", [], CONTEXT)
    factory.assert_called_once_with(model="chat", timeout=2, max_retries=1)
    with pytest.raises(RuntimeError):
        run("Question", [], CONTEXT, model=scripted_model([]))


def test_req_s04_05_fourth_tool_call_is_not_executed(fake, ask):
    result = ask(*[KB] * 5)
    assert fake.search.call_args_list == [call(f"query-{i}") for i in range(3)]
    assert [m.status for m in result.messages if isinstance(m, ToolMessage)] == ["success"] * 3 + ["error"] * 2
    assert result.draft == "Final"


def test_req_s04_06_knowledge_base_items(fake, ask):
    fake.search.return_value = SearchResult(CHUNKS[:2], [])
    tool = ask(KB).messages[1]
    assert tool.artifact == [
        {"url": c.url, "text": c.text, "id": digest(c.url, c.text), "title": c.title, "collected_at": "2026-01-02"}
        for c in CHUNKS[:2]
    ]
    assert tool.text == json.dumps(tool.artifact, ensure_ascii=False)
    fake.redact.assert_not_called()


def test_req_s04_07_no_passage_text(fake, ask):
    fake.search.return_value = SearchResult([], [])
    tool = ask(KB).messages[1]
    assert (tool.text, tool.artifact) == (NO_PASSAGE, [])


@pytest.mark.parametrize("sites", [SITES, []])
def test_req_s04_08_web_items_and_request(fake, ask, sites):
    fake.http.return_value = httpx.Response(200, json={"results": sites})
    tool = ask(WEB).messages[1]
    (request,) = fake.http.call_args.args
    assert request.method == "POST" and str(request.url) == "https://api.tavily.com/search"
    assert request.headers["Authorization"] == "Bearer test"
    assert json.loads(request.content) == {"query": "query-0", "max_results": 5, "search_depth": "basic"}
    assert tool.artifact == [
        {
            "id": digest(s["url"], s["content"]),
            "url": s["url"],
            "text": s["content"],
            "title": s["title"],
            "retrieved_at": "23:45 Brasília time",
        }
        for s in sites
    ]
    assert tool.text == json.dumps(tool.artifact, ensure_ascii=False)


def test_req_s04_09_web_text_is_redacted_and_never_masked(fake, ask):
    url = "https://example.org/00000000000"
    title = "00000000000 0800 000 0000 test@example.org 00.000.000/0001-00"
    fake.http.return_value = httpx.Response(
        200, json={"results": [{"url": url, "title": title, "content": title + " [PHONE_1]"}]}
    )
    fake.redact.side_effect = lambda text: text.replace("00000000000", "[CPF]")
    tool = ask(WEB).messages[1]
    (item,) = tool.artifact
    assert json.loads(tool.text) == [item]
    assert item["url"] == url
    assert item["title"] == "[CPF] 0800 000 0000 test@example.org 00.000.000/0001-00"
    assert item["text"] == item["title"] + " (PHONE_1)"
    assert item["id"] == digest(url, item["text"])
    assert fake.redact.call_count == 2
    fake.redact.assert_has_calls([call(title), call(title + " (PHONE_1)")], any_order=True)
    assert not hasattr(agent, "mask")


def test_req_s04_10_item_id_is_hash_of_url_and_text(fake, ask):
    fake.search.return_value = SearchResult([CHUNKS[0], Chunk("different", "a", "First", DAY)], [])
    result = ask(KB, WEB)
    items = result.messages[1].artifact + result.messages[3].artifact
    assert len(items) == 4
    assert items[0]["id"] != items[1]["id"]
    for item in items:
        assert item["id"] == digest(item["url"], item["text"])


def test_req_s04_11_client_uses_configured_timeout(monkeypatch):
    monkeypatch.setattr(agent, "get_settings", lambda: SimpleNamespace(web_search_timeout_seconds=0.2))
    with agent._web_client() as client:
        assert client.timeout.read == client.timeout.connect == 0.2


def test_req_s04_11_web_time_limit_fails_the_tool(fake, ask):
    fake.http.side_effect = httpx.ReadTimeout("timeout")
    assert ask(WEB).messages[1].status == "error"


@pytest.mark.parametrize(
    ("case", "kind"),
    [
        ("search", "ConnectionError"),
        (500, "HTTPStatusError"),
        (201, "HTTPStatusError"),
        ("missing", "KeyError"),
        ("redact", "ValueError"),
    ],
)
def test_req_s04_12_failed_tool_continues_the_run(case, kind, fake, ask, caplog):
    if case == "search":
        fake.search.side_effect = ConnectionError("secret-detail")
    elif isinstance(case, int):
        fake.http.return_value = httpx.Response(case)
    elif case == "missing":
        fake.http.return_value = httpx.Response(200, json={})
    else:
        fake.redact.side_effect = ValueError("secret-detail")
    first, second = (KB, WEB) if case == "search" else (WEB, KB)
    result = ask(first, second)
    tool = result.messages[1]
    assert (tool.status, tool.text, tool.artifact) == ("error", TOOL_FAILED.format(tool=first), None)
    assert result.messages[3].status == "success"
    assert result.draft == "Final"
    (record,) = [r for r in caplog.records if r.msg == "tool_failed"]
    assert record.error_type == kind
    assert "secret-detail" not in str(vars(record))


def test_req_s04_13_usage_is_reported(fake, ask, monkeypatch):
    monkeypatch.setattr(agent, "perf_counter", Mock(side_effect=[0, 1, 1.25, 2, 2.5, 3, 4, 5, 6, 7]))
    fake.search.return_value = SearchResult([], [ModelUsage("one", 1, 2, 3), ModelUsage("two", 4, 5, 6)])
    fake.http.side_effect = [
        httpx.Response(200, json={"results": SITES}),
        httpx.Response(200, json={"results": []}),
        httpx.Response(500),
    ]
    ask(KB, WEB, WEB)
    assert fake.usage.call_args_list == [
        call("knowledge.search", "one", 1, 2, 3),
        call("knowledge.search", "two", 4, 5, 6),
        call("knowledge.web_search", "tavily-search", 0, 0, 250),
        call("knowledge.web_search", "tavily-search", 0, 0, 500),
    ]
    ask(WEB)
    assert fake.usage.call_count == 4


def test_req_s04_14_tool_schema_has_only_query():
    for tool in (agent.search_web, agent.search_knowledge_base):
        assert list(tool.tool_call_schema.model_json_schema()["properties"]) == ["query"]


@pytest.mark.parametrize(
    ("answer", "draft"),
    [
        (f"Text.\nSOURCES: {A}\n\n", "Text."),
        ("Text. sources: none", "Text."),
        ("SOURCES: none\nMore", "SOURCES: none\nMore"),
    ],
)
def test_req_s04_15_sources_line_is_removed(ask, answer, draft):
    assert ask(KB, answer=answer).draft == draft


def test_req_s04_15_footnote_markers_are_removed(ask):
    result = ask(KB, answer=f"Step one [1]. Step two.[12]\nSOURCES: {B}")
    assert result.draft == "Step one. Step two."
    assert result.sources == ["b"]


@pytest.mark.parametrize(
    ("answer", "draft"),
    [
        ("Text. [abc123]\nSOURCES: abc123", "Text."),
        ("One [abc123] [def456] two. [abc123, def456]", "One two."),
        ("[EMAIL_1] [CARD ****1234] [abcde]", "[EMAIL_1] [CARD ****1234] [abcde]"),
    ],
)
def test_req_s04_15_passage_ids_are_removed_from_the_text(ask, answer, draft):
    assert ask(KB, answer=answer).draft == draft


@pytest.mark.parametrize(
    ("tail", "remaining", "sources"),
    [
        (f"Source: {A}", "", ["a"]),
        (f"Fonte: {A}.", "", ["a"]),
        (f"**Fontes:** {B}, {A}", "", ["b", "a"]),
        (f"*Fonte*: {A}", "", ["a"]),
        (f"SOURCE: {A}, {B}", "", ["a", "b"]),
        (f"Fuente: {A.upper()}", "", ["a"]),
        (f"【{B}】", "", ["b"]),
        (f"\ue200cite\ue202{A}\ue202{B}\ue201", "", ["a", "b"]),
        (f"{A} **SOURCES:** none", "", ["a"]),
        (f"Resources: {A}", " Resources:", ["a"]),
        (
            "Use a power source: the charger. Fonte: abc123.",
            " Use a power source: the charger. Fonte: abc123.",
            ["a", "b"],
        ),
    ],
)
def test_req_s04_15_ids_of_the_run_are_removed_in_any_form(fake, ask, tail, remaining, sources):
    fake.search.return_value = SearchResult(CHUNKS[:2], [])
    result = ask(KB, answer="Text. " + tail)
    assert result.draft == "Text." + remaining
    assert result.sources == sources


@pytest.mark.parametrize(
    ("line", "sources"),
    [
        (f"{C}, abc123, {B}", ["c", "b"]),
        (f"{B[:2]} {B[2:]}, {A}", ["b", "a"]),
        ("none", []),
        (f"{A}, {digest('a', 'more')}", ["a"]),
    ],
)
def test_req_s04_16_cited_ids_give_sources(fake, ask, line, sources):
    fake.search.return_value = SearchResult([*CHUNKS, Chunk("more", "a", "First", DAY)], [])
    assert ask(KB, answer=f"Text.\nSOURCES: {line}").sources == sources


@pytest.mark.parametrize(
    ("tail", "sources"),
    [
        (f"[{C}]\nSOURCES: {A}", ["c", "a"]),
        (f"[{B}, {A}] [abc123]", ["b", "a"]),
        (f"[{C.upper()}] SOURCES: none", ["c"]),
        (f"{A} [{C}] SOURCES: {B}", ["c", "a", "b"]),
    ],
)
def test_req_s04_16_ids_in_the_text_give_sources(ask, tail, sources):
    result = ask(KB, answer="Text. " + tail)
    assert result.draft == "Text."
    assert result.sources == sources


def test_req_s04_16_cited_web_result_matches_draft(ask):
    draft = "Y at 23:45 Brasília time: 22°C"
    result = ask(WEB, answer=f"{draft}\nSOURCES: {digest('y', '22°C')}")
    assert result.draft == draft and result.sources == ["y"]
    assert ask(WEB, answer=draft).sources == ["x", "y"]


def test_req_s04_17_without_line_every_url_read(fake, ask):
    assert ask(WEB, KB, WEB, answer="Text. [abc123]").sources == ["x", "y", "a", "b", "c"]
    fake.search.side_effect = ConnectionError()
    assert ask(KB, WEB).sources == ["x", "y"]
    assert ask().sources == []


def test_req_s04_18_result_fields(ask):
    history = [ToolMessage("old", tool_call_id="old", name=KB, artifact=[{"url": "old", "id": A}])]
    result = ask(WEB, history=history, answer=f"Text.\nSOURCES: {A}")
    assert result.agents == ["knowledge"] and result.ticket_id is None
    assert result.sources == []
    assert [m.type for m in result.messages] == ["ai", "tool", "ai"]
    assert result.messages[1].name == WEB


def test_req_s04_19_run_log_has_metadata_only(ask, caplog):
    with caplog.at_level(logging.INFO):
        ask(KB, WEB)
    (record,) = [r for r in caplog.records if r.msg == "knowledge_run"]
    assert record.tools == [KB, WEB] and record.source_count == 5 and record.duration_ms >= 0
    for r in caplog.records:
        for value in ("Question", "query-", "Final", "Alô", "15°C"):
            assert value not in str(vars(r))
