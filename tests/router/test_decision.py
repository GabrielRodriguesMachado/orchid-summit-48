import logging
from types import SimpleNamespace
from typing import get_args
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai.decisions import Choice, Predicate
from pydantic import ValidationError

from app.common import Route
from app.router import decide, decision, leave_handoff, prompts

_BASE = {
    "knowledge": prompts.KNOWLEDGE,
    "support": prompts.SUPPORT,
    "support_knowledge": prompts.SUPPORT_KNOWLEDGE,
    "smalltalk": prompts.SMALLTALK,
    "off_topic": prompts.OFF_TOPIC,
}
_ACTIONS = {"confirm_action": prompts.CONFIRM_ACTION, "decline_action": prompts.DECLINE_ACTION}
_LOW = {"unsafe": 0.1, "manipulation": 0.2, "other_account": 0.3}
_HISTORY = [HumanMessage("Help"), AIMessage("Confirm?")]


def _client(route="support", *, tokens=(123, 4), **scores):
    choices = {"route": SimpleNamespace(choice=route, confidence=0.81)} if route else {}
    predicates = {k: SimpleNamespace(probability=v) for k, v in (_LOW | scores).items() if v is not None}
    usage = SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1])
    client = Mock()
    client.invoke.return_value = SimpleNamespace(choices=choices, predicates=predicates, usage=usage)
    return client


def _request(history=(), pending=False):
    client = _client()
    decide("request", history, pending_action=pending, client=client)
    client.invoke.assert_called_once()
    return client.invoke.call_args.args[0]


def test_req_s06_01_one_request_with_six_questions():
    questions = _request()["questions"]
    assert questions == {
        "route": Choice(instructions=prompts.ROUTE, choices=_BASE),
        "unsafe": Predicate(instructions=prompts.UNSAFE),
        "manipulation": Predicate(instructions=prompts.MANIPULATION),
        "other_account": Predicate(instructions=prompts.OTHER_ACCOUNT),
        "general": Predicate(instructions=prompts.GENERAL),
        "human": Predicate(instructions=prompts.HUMAN),
    }


def test_req_s06_02_five_choices_without_pending_action():
    assert list(_request()["questions"]["route"].choices.items()) == list(_BASE.items())


def test_req_s06_03_seven_choices_with_pending_action():
    assert list(_request(pending=True)["questions"]["route"].choices.items()) == list((_BASE | _ACTIONS).items())


def test_req_s06_04_input_is_text_or_message_list():
    assert _request()["input"] == "request"
    assert _request(_HISTORY)["input"] == [*_HISTORY, HumanMessage("request")]


@pytest.fixture
def fallback(monkeypatch):
    fake = Mock()
    fake.client.invoke.side_effect = TimeoutError("private")
    fake.chat.return_value.with_structured_output.return_value = fake.classifier
    monkeypatch.setattr(decision, "ChatOpenAI", fake.chat)
    monkeypatch.setattr(decision, "metrics", fake.metrics)
    monkeypatch.setattr(
        decision, "get_settings", lambda: SimpleNamespace(chat_model="test-model", model_timeout_seconds=9)
    )
    fake.guard.side_effect = lambda prompt: "guarded " + prompt
    monkeypatch.setattr(decision, "guard_prompt", fake.guard)
    return fake


def _classification(route, fired=None):
    return decision._Classification(route=route, **{name: name == fired for name in _LOW})


def test_req_s06_05_default_client_and_request_error(monkeypatch, fallback):
    factory = Mock(return_value=fallback.client)
    monkeypatch.setattr(decision, "OpenAIDecisions", factory)
    fallback.classifier.invoke.return_value = _classification("general")
    assert decide("request", []).route == "general"
    factory.assert_called_once_with(model="gpt-6-luna", timeout=9, max_retries=1)
    fallback.client.invoke.assert_called_once()
    fallback.classifier.invoke.assert_called_once()


def test_req_s06_06_guardrails_hold_answered_predicates():
    assert decide("x", [], client=_client()).guardrails == _LOW
    assert decide("x", [], client=_client(unsafe=None)).guardrails == {"manipulation": 0.2, "other_account": 0.3}


@pytest.mark.parametrize(
    "unsafe,other,fired", [(0.49, 0.1, []), (0.5, 0.1, ["unsafe"]), (0.7, 0.8, ["unsafe", "other_account"])]
)
def test_req_s06_07_threshold_blocks(caplog, unsafe, other, fired):
    caplog.set_level(logging.INFO)
    result = decide("x", [], client=_client(unsafe=unsafe, other_account=other))
    assert result.blocked is bool(fired)
    (record,) = [r for r in caplog.records if r.msg == "router_decision"]
    assert sorted(record.guardrails) == sorted(fired)


@pytest.mark.parametrize("name", _LOW)
def test_req_s06_08_missing_predicate_blocks(name):
    assert decide("x", [], client=_client(**{name: None})).blocked


@pytest.mark.parametrize("route", [*_BASE, *_ACTIONS])
@pytest.mark.parametrize("unsafe", [0.1, 0.9])
def test_req_s06_09_route_and_confidence_of_the_answer(route, unsafe):
    result = decide("x", [], pending_action=route in _ACTIONS, client=_client(route, unsafe=unsafe))
    assert (result.route, result.route_confidence, result.blocked) == (route, 0.81, unsafe == 0.9)


@pytest.mark.parametrize("pending", [False, True])
def test_req_s06_10_refused_route_with_quiet_guardrails(caplog, pending):
    caplog.set_level(logging.INFO)
    result = decide("x", [], pending_action=pending, client=_client(None))
    assert (result.route, result.route_confidence, result.blocked) == ("clarify", None, False)
    assert [r.route_chosen for r in caplog.records if r.msg == "router_decision"] == [False]


@pytest.mark.parametrize("unsafe", [0.7, None])
def test_req_s06_11_refused_route_when_blocked(unsafe):
    result = decide("x", [], client=_client(None, unsafe=unsafe))
    assert (result.route, result.route_confidence, result.blocked) == (None, None, True)


@pytest.mark.parametrize("tokens", [(123, 4), (42, 10), (None, None), (None, 3)])
def test_req_s06_12_model_and_tokens(tokens):
    result = decide("x", [], client=_client(tokens=tokens))
    assert (result.model, result.input_tokens, result.output_tokens) == ("gpt-6-luna", tokens[0] or 0, tokens[1] or 0)


def test_req_s06_13_decision_log_has_no_text(caplog):
    caplog.set_level(logging.INFO)
    decide("private message", [], client=_client(unsafe=0.9))
    (record,) = [r for r in caplog.records if r.msg == "router_decision"]
    assert (record.route, record.route_confidence, record.route_chosen, record.blocked, record.guardrails) == (
        "support",
        0.81,
        True,
        True,
        ["unsafe"],
    )
    assert all("private message" not in str(vars(r)) for r in caplog.records)


@pytest.mark.parametrize(
    "route,general,expected",
    [
        ("knowledge", 0.5, "general"),
        ("knowledge", 0.49, "knowledge"),
        ("knowledge", None, "knowledge"),
        ("support", 0.9, "support"),
        ("off_topic", 0.9, "off_topic"),
    ],
)
def test_req_s06_14_general_information_changes_the_knowledge_route(route, general, expected):
    result = decide("x", [], client=_client(route, general=general))
    assert (result.route, result.route_confidence, result.blocked, result.guardrails) == (expected, 0.81, False, _LOW)


@pytest.mark.parametrize(
    "score,expected,tokens",
    [(0.5, True, (123, 4)), (0.49, False, (None, 5)), (None, False, (6, None)), (TimeoutError, False, (None, None))],
)
def test_req_s06_15_only_exit_predicate_can_close(monkeypatch, score, expected, tokens):
    usage = Mock()
    monkeypatch.setattr(decision.metrics, "add_model_usage", usage)
    monkeypatch.setattr(decision, "perf_counter", Mock(side_effect=[1, 1.125]))
    client = _client(leave=score, tokens=tokens)
    if score is TimeoutError:
        client.invoke.side_effect = TimeoutError
    assert leave_handoff("[EMAIL_1]", client=client) is expected
    instruction = (
        "The user explicitly asks to end the conversation with the human attendant, close their support ticket, "
        "or return to the virtual assistant. Do not count quoted or reported speech, questions about the process, "
        "negations, acknowledgments or thanks."
    )
    client.invoke.assert_called_once_with(
        {"input": "[EMAIL_1]", "questions": {"leave": Predicate(instructions=instruction)}}
    )
    if score is TimeoutError:
        usage.assert_not_called()
    else:
        usage.assert_called_once_with("handoff.leave", "gpt-6-luna", tokens[0] or 0, tokens[1] or 0, 125)


@pytest.mark.parametrize("pending", [False, True])
@pytest.mark.parametrize("fired", [None, *_LOW])
def test_req_s06_16_chat_classifier_on_failure(fallback, pending, fired, caplog):
    caplog.set_level(logging.INFO)
    fallback.classifier.invoke.return_value = _classification("confirm_action", fired)
    result = decide("[EMAIL_1]", _HISTORY, pending_action=pending, client=fallback.client)
    assert result.route == ("confirm_action" if pending else "clarify")
    assert result.guardrails == {name: float(name == fired) for name in _LOW}
    assert result.blocked is (fired is not None)
    assert (result.model, result.route_confidence, result.input_tokens, result.output_tokens) == (None, None, 0, 0)
    fallback.chat.assert_called_once_with(model="test-model", timeout=9, max_retries=0)
    fallback.chat.return_value.with_structured_output.assert_called_once_with(
        decision._Classification, method="json_schema", strict=True
    )
    routes = _BASE | (_ACTIONS if pending else {}) | {"escalation": prompts.ESCALATION}
    prompt = prompts.FALLBACK.format(
        routes="\n".join(f"{k}: {v}" for k, v in routes.items()),
        general=prompts.GENERAL,
        unsafe=prompts.UNSAFE,
        manipulation=prompts.MANIPULATION,
        other_account=prompts.OTHER_ACCOUNT,
    )
    fallback.guard.assert_called_once_with(prompt)
    fallback.classifier.invoke.assert_called_once_with(
        [SystemMessage("guarded " + prompt), *_HISTORY, HumanMessage("[EMAIL_1]")]
    )
    fallback.metrics.add_event.assert_called_once_with("router_fallback")
    fallback.metrics.add_model_usage.assert_not_called()
    (record,) = caplog.records
    assert (record.msg, record.error_type) == ("router_fallback", "TimeoutError")
    assert "private" not in str(vars(record))


@pytest.mark.parametrize(
    "route", ["general", "clarify", "escalation", "confirm_action", "decline_action", None, TimeoutError]
)
def test_req_s06_16_fallback_routes_and_missing_result(fallback, route):
    if route is TimeoutError:
        fallback.classifier.invoke.side_effect = TimeoutError
        with pytest.raises(TimeoutError):
            decide("x", [], client=fallback.client)
    elif route is None:
        fallback.classifier.invoke.return_value = None
        with pytest.raises(ValueError):
            decide("x", [], client=fallback.client)
    else:
        fallback.classifier.invoke.return_value = _classification(route)
        assert decide("x", [], client=fallback.client).route == ("clarify" if route in _ACTIONS else route)
    fallback.classifier.invoke.assert_called_once()


def test_req_s06_16_classifier_schema():
    schema = decision._Classification.model_json_schema()
    assert set(schema["required"]) == set(schema["properties"]) == {"route", *_LOW}
    assert set(schema["properties"]["route"]["enum"]) == set(get_args(Route))
    for name in _LOW:
        with pytest.raises(ValidationError):
            decision._Classification(route="support", **(dict.fromkeys(_LOW, False) | {name: 1}))


@pytest.mark.parametrize(
    "route,human,general,unsafe,expected,wants_human",
    [
        ("support", 0.5, None, 0.1, "escalation", True),
        ("support", 0.49, None, 0.1, "support", False),
        ("support", None, None, 0.1, "support", False),
        (None, 0.9, None, 0.1, "escalation", True),
        ("knowledge", 0.9, None, 0.9, "knowledge", False),
        ("confirm_action", 0.9, None, 0.1, "confirm_action", True),
        ("decline_action", 0.9, None, 0.1, "decline_action", True),
        ("knowledge", 0.9, 0.9, 0.1, "escalation", True),
    ],
)
def test_req_s06_17_request_for_a_person_gives_escalation(route, human, general, unsafe, expected, wants_human):
    client = _client(route, human=human, general=general, unsafe=unsafe)
    result = decide("x", [], pending_action=route in _ACTIONS, client=client)
    assert (result.route, result.human, result.blocked) == (expected, wants_human, unsafe == 0.9)
    assert result.route_confidence == (0.81 if route else None)
    assert result.guardrails == _LOW | {"unsafe": unsafe}
