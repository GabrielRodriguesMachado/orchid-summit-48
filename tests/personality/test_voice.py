import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.common import FIXED_TEXTS, leaked
from app.personality import fixed, language, prompts, repair, rewrite, smalltalk, voice

TODAY = "2026-12-10"
VALUES = {
    "handoff_opened": {"ticket_id": "T1", "hours": 24},
    "ticket_expired": {"ticket_id": "T1", "hours": 24},
    "handoff_closed": {"ticket_id": "T1"},
    "action_proposed": {"minutes": 10},
    "action_done": {"protocol": "P1"},
}
CALLS = [
    (rewrite, ("draft-value", "sample-value")),
    (repair, ("draft-value", "reason-value", ["evidence-value"])),
    (smalltalk, ("sample-value", [])),
    (language, ("sample-value",)),
]


@pytest.fixture(params=["", "guarded "])
def mark(monkeypatch, request):
    if request.param:
        guard = Mock(side_effect=lambda text: request.param + text)
        monkeypatch.setattr(voice, "guard_prompt", guard)
    yield request.param
    if request.param:
        guard.assert_called_once()


def test_req_s07_01_rewrite_sends_prompt_and_layout(scripted_model, mark):
    model = scripted_model([AIMessage("  Answer [EMAIL_1]\n")])
    draft = "Keep {braces} and [EMAIL_1]"
    assert rewrite(draft, "Sample", model=model) == "Answer [EMAIL_1]"
    assert model.calls == [
        [
            SystemMessage(mark + prompts.SYSTEM.format(today=TODAY)),
            HumanMessage(prompts.HUMAN.format(user_message="Sample", draft=draft)),
        ]
    ]


@pytest.mark.parametrize(
    "items,expected", [(["a: first", "b: second"], "a: first\nb: second"), ([], "(none)"), ([""], "")]
)
def test_req_s07_02_repair_sends_reason_evidence_and_text(scripted_model, mark, items, expected):
    model = scripted_model([AIMessage(" Corrected\n")])
    assert repair("Text", "Reason", items, model=model) == "Corrected"
    assert model.calls == [
        [
            SystemMessage(mark + prompts.REPAIR_SYSTEM.format(today=TODAY)),
            HumanMessage(prompts.REPAIR_HUMAN.format(reason="Reason", evidence=expected, text="Text")),
        ]
    ]


@pytest.mark.parametrize("dialogue", [[], [HumanMessage("Hi"), AIMessage("Hello")]])
def test_req_s07_03_smalltalk_sends_dialogue_then_message(scripted_model, mark, dialogue):
    model = scripted_model([AIMessage(" Hello\n")])
    assert smalltalk("Repeat", dialogue, model=model) == "Hello"
    system = prompts.SMALLTALK_SYSTEM.format(today=TODAY)
    assert (
        "apologize in one sentence, ask what happened, and say that the merchant can ask for a human attendant"
        in system
    )
    assert model.calls == [
        [SystemMessage(mark + system + "\n" + prompts.CAPABILITIES), *dialogue, HumanMessage("Repeat")]
    ]


def test_req_s07_11_capabilities_are_not_a_guarded_prompt(scripted_model, monkeypatch):
    guard = Mock(wraps=voice.guard_prompt)
    monkeypatch.setattr(voice, "guard_prompt", guard)
    smalltalk("Hello", [], model=scripted_model([AIMessage("Hi")]))
    guard.assert_called_once_with(prompts.SMALLTALK_SYSTEM.format(today=TODAY))
    assert not leaked(prompts.CAPABILITIES)
    assert leaked(prompts.SMALLTALK_SYSTEM.format(today=TODAY))


@pytest.mark.parametrize(
    "reply,expected",
    [
        ("pt", "pt"),
        ("en", "en"),
        ("es", "es"),
        (" PT\n", "pt"),
        ("other", "en"),
        ("", "en"),
        ("The code of the language is pt.", "en"),
    ],
)
def test_req_s07_04_language_reads_one_code(scripted_model, mark, reply, expected):
    model = scripted_model([AIMessage(reply)])
    assert language("Sample", model=model) == expected
    assert model.calls == [[SystemMessage(mark + prompts.LANGUAGE.format(today=TODAY)), HumanMessage("Sample")]]


@pytest.mark.parametrize("kind", FIXED_TEXTS)
@pytest.mark.parametrize("code", ["pt", "en", "es"])
def test_req_s07_05_fixed_with_language_calls_no_model(scripted_model, kind, code):
    model = scripted_model([])
    values = VALUES.get(kind, {})
    result = fixed(kind, "Sample", language=code, model=model, **values)
    assert result == FIXED_TEXTS[kind][code].format(**values)
    assert "{" not in result and "}" not in result
    assert not model.calls


def test_req_s07_05_missing_protocol_raises():
    with pytest.raises(KeyError, match="protocol"):
        fixed("action_done", "Sample", language="pt")


@pytest.mark.parametrize("reply,expected", [("es", "es"), ("other", "en")])
def test_req_s07_06_fixed_without_language_classifies_the_sample(scripted_model, reply, expected):
    model = scripted_model([AIMessage(reply)])
    assert fixed("refusal", "Sample", model=model) == FIXED_TEXTS["refusal"][expected]
    assert fixed("refusal", "Sample", language="pt", model=model) == FIXED_TEXTS["refusal"]["pt"]
    assert model.calls == [[SystemMessage(prompts.LANGUAGE.format(today=TODAY)), HumanMessage("Sample")]]


@pytest.mark.parametrize("function,args", CALLS)
def test_req_s07_07_default_model_and_model_error(monkeypatch, scripted_model, function, args):
    constructor = Mock(return_value=scripted_model([AIMessage("pt")]))
    monkeypatch.setattr(voice, "ChatOpenAI", constructor)
    monkeypatch.setattr(
        voice, "get_settings", lambda: SimpleNamespace(chat_model="test-model", model_timeout_seconds=7)
    )
    assert function(*args) == "pt"
    constructor.assert_called_once_with(model="test-model", timeout=7, max_retries=1)
    model = scripted_model([])
    with pytest.raises(StopIteration):
        function(*args, model=model)
    assert len(model.calls) == 1


@pytest.mark.parametrize("function,args", [*CALLS, (fixed, ("refusal", "Sample"))])
def test_req_s07_08_block_content_gives_plain_text(scripted_model, function, args):
    text = "pt" if function in (language, fixed) else "Olá"
    model = scripted_model([AIMessage(content=[{"type": "text", "text": f" {text} "}])])
    assert function(*args, model=model) == (FIXED_TEXTS["refusal"]["pt"] if function is fixed else text)


@pytest.mark.parametrize("function,args", CALLS)
def test_req_s07_09_logs_have_duration_and_no_text(scripted_model, caplog, function, args):
    with caplog.at_level(logging.INFO, logger=voice.__name__):
        function(*args, model=scripted_model([AIMessage("reply-value")]))
    (record,) = [r for r in caplog.records if r.name == voice.__name__]
    assert record.getMessage() == f"personality_{function.__name__}"
    assert record.duration_ms >= 0
    for record in caplog.records:
        for value in ("sample-value", "draft-value", "reply-value", "reason-value", "evidence-value"):
            assert value not in str(vars(record))


@pytest.mark.parametrize("kind", FIXED_TEXTS)
def test_req_s07_10_fixed_answers_in_english_when_the_model_fails(scripted_model, caplog, kind):
    values = VALUES.get(kind, {})
    model = scripted_model([])
    assert fixed(kind, "Olá", model=model, **values) == FIXED_TEXTS[kind]["en"].format(**values)
    assert len(model.calls) == 1
    (record,) = [r for r in caplog.records if r.getMessage() == "personality_language_failed"]
    assert record.levelno == logging.WARNING
    assert record.error_type == "StopIteration"
    assert all("Olá" not in str(vars(r)) for r in caplog.records)


def test_req_s07_10_model_creation_failure(monkeypatch, caplog):
    monkeypatch.setattr(voice, "get_settings", Mock())
    monkeypatch.setattr(voice, "ChatOpenAI", Mock(side_effect=RuntimeError("private")))
    assert fixed("unconfirmed", "Olá") == FIXED_TEXTS["unconfirmed"]["en"]
    (record,) = caplog.records
    assert record.error_type == "RuntimeError"
    assert "private" not in str(vars(record))
    with pytest.raises(RuntimeError):
        language("Olá")
