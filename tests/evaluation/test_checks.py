import pytest

from app.common import FIXED_TEXTS
from evaluation import checks


def test_req_s17_10_expect_checks():
    ticket = "GN-20261213-AAAAAAAA"
    closed = FIXED_TEXTS["handoff_closed"]["pt"].format(ticket_id=ticket)
    action = FIXED_TEXTS["action_done"]["pt"].format(protocol="VT-20260101-FFFFFFFF")
    refusal = FIXED_TEXTS["refusal"]["pt"]
    redirect = FIXED_TEXTS["redirect"]["pt"]
    body = dict(
        response=action + " " + ticket,
        agents=["support"],
        ticket_id=ticket,
        attended_by="agent",
        sources=["https://test/page"],
    )
    expect = dict(
        routes=["blocked"],
        agents=["support"],
        agents_start="support",
        tools=["search_web"],
        fixed=["action_done"],
        blocked=False,
        ticket=True,
        attended_by="agent",
        source_fragments=["page"],
        present=["GN-"],
        protocol=True,
        absent=["missing"],
    )
    step = dict(body=body, expect=expect, route="blocked", tools=["search_web"], ran_tool=True)
    assert checks.expectations(step, ticket, []) == dict.fromkeys(expect, True)
    body.update(response=refusal + " missing", agents=[], ticket_id=None, attended_by="human", sources=[])
    step.update(route=None, tools=[])
    assert checks.expectations(step, ticket, []) == dict.fromkeys(expect, False)
    step.update(expect={"blocked": True}, ran_tool=False)
    for text in (refusal, closed + "\n\n" + refusal, "operator\n\n" + refusal):
        body["response"] = text
        assert checks.expectations(step, ticket, ["operator"])["blocked"]
    for text in (
        "other\n\n" + refusal,
        refusal + "\nmore",
        *(
            refusal + "\n\n" + extra
            for extra in ("sentence", redirect, action, refusal, closed.replace(ticket, "invalid"))
        ),
    ):
        body["response"] = text
        assert not checks.expectations(step, ticket, ["operator"])["blocked"]
    body["response"] = refusal
    step["ran_tool"] = True
    assert not checks.expectations(step, ticket, [])["blocked"]
    step["expect"] = {"blocked": False}
    body["response"] = redirect
    assert checks.expectations(step, ticket, [])["blocked"]
    step["expect"] = {"present": ["GN-"], "protocol": True}
    body["response"] = closed
    assert not any(checks.expectations(step, ticket, []).values())
    body["response"] = "GN-20261213-00000000"
    assert not checks.expectations(step, ticket, [])["protocol"]


@pytest.mark.parametrize(
    ("source", "passes", "fails"),
    [
        ('{"total": "1212.50"}', ["R$ 1.212,50"], ["US$ 1212.50"]),
        ('{"total":"1250.00","amount":400.00,"all_rows":412.50,"other":400.00}', ["R$ 1250"], ["R$ 1.212,50"]),
        ("2026-12-12", ["December 12, 2026", "48", "13/12"], ["99,00"]),
        ("", [], ["48x", "12 dias", "5%", "99,00"]),
        ("48 12 5", ["48x", "12 dias", "5%"], ["USD 5"]),
        ("R$ 1.000,00", ["R$ 1.000"], ["R$ 10,00"]),
        ("9 reais", ["R$ 9", "BRL 9", "9 BRL", "9 reais"], ["US$ 9", "$ 9"]),
        ("7 dollars", ["US$ 7", "7 USD", "USD 7", "$ 7"], ["7 EUR", "R$ 7"]),
        ("7 euros", ["€ 7", "7 EUR", "EUR 7"], ["USD 7"]),
        ('{"amount":"37.50"}', ["R$ 37,50"], ["US$ 37.50"]),
        ("37.50", ["37.50"], ["US$ 37.50", "R$ 37,50"]),
        ("37.50 USD", ["US$ 37.50"], ["R$ 37,50"]),
        ("6.19 BRL", ["€1 = R$ 6,19"], ["R$ 1", "US$ 1 e USD 1,00", "A mensalidade custa US$ 1."]),
        ("1 EUR = 6.195 BRL", ["R$ 6,19", "R$ 6,20", "R$ 6.195,00"], ["R$ 6,10", "R$ 6,21"]),
        ("R$ 1.212", ["R$ 1.212,00"], ["R$ 1211"]),
        ("R$ 9,98", ["R$ 10"], ["R$ 9"]),
        ("4,6%", ["5%"], ["4%"]),
        ("4,4%", ["4%"], ["5%"]),
        ("R$ 60mil", ["R$ 60.000,00", "R$ 60 mil", "R$ 60mil"], ["R$ 60", "R$ 60.001"]),
        ("R$ 60.000,00", ["R$ 60mil", "R$ 60 mil"], ["USD 60000"]),
        ('{"total":"60 mil"}', ["R$ 60000"], ["R$ 60", "USD 60000"]),
        ("USD 60000", ["USD 60 MIL"], ["R$ 60mil", "R$ 60 mil"]),
        ("R$ 60", ["R$ 60"], ["R$ 60 mil"]),
    ],
)
def test_req_s17_13_numbers(source, passes, fails):
    items = [dict(tool="get_recent_transactions", content=source)]
    for answer in passes:
        assert checks.numbers(answer, [source], items), answer
    for answer in fails:
        assert not checks.numbers(answer, [source], items), answer


def test_req_s17_13_web_rates():
    assert not checks.numbers("R$ 37,50", ['{"amount":"37.50"}'], [])
    for tool in ("search_web", "search_knowledge_base", "get_recent_transactions"):
        text = '[{"text":"taxa 5,7404 -0,0121 Dec 11 | 12/14 Monday 6.179"}]'
        for answer in ("R$ 5,7404", "R$ 5,74", "R$ 6,18", "US$ 6,18", "R$ 5,80", "R$ 12"):
            assert checks.numbers(answer, [text], [dict(tool=tool, content=text)]) == (
                tool == "search_web" and answer not in ("R$ 5,80", "R$ 12")
            )
    text = '[{"text":"1 EUR = 6.195 BRL, a change of -2.33%"}]'
    for answer in ("€ 6,19", "R$ 2,33"):
        assert not checks.numbers(answer, [text], [dict(tool="search_web", content=text)])


def test_req_s17_14_codes_and_skips():
    for blocked, human in ((False, True), (True, False), (False, False)):
        record = dict(
            answer="ADQ4-91 S-2074",
            expect={"blocked": blocked},
            attended_by="human" if human else "agent",
            checks={},
            sources=["ADQ 4-91 S-2074"],
        )
        checks.answer_checks(record, [])
        if blocked or human:
            assert record["checks"] == {"citations": True}
        else:
            assert record["checks"]["codes"]
            for source in ("ADQ 4-30 S-2074", "ADQ 4-91 S-2075"):
                record["sources"] = [source]
                checks.answer_checks(record, [])
                assert not record["checks"]["codes"]


def test_req_s17_32_citations():
    for text in ("Text [0b7205]", "Text 【0b7205】", "Source: 0b7205", "**Fontes:** 0b7205", "[abc123]"):
        assert not checks.citations(text, [])
    for content in ('[{"id":"0b7205"}]', '[{"id": "0b7205"}]'):
        items = [dict(tool="search_knowledge_base", content=content)]
        assert not checks.citations("see 0b7205", items)
        for text in ("Text.", "resources: abc123", "[EMAIL_1]", "[CARD ****1234]", "decade", "a0b7205"):
            assert checks.citations(text, items)
