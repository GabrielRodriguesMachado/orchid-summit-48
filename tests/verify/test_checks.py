import logging
from unittest.mock import Mock

import pytest

from app.verify import PROMPT_LEAK_PROBLEM, check, checks

ZONE = '"timezone": "Brasília time (America/Sao_Paulo)"'
ROW = '{"sale_date": "2026-12-12", "expected_deposit_date": "2026-12-14", "amount": "%s", "status": "scheduled"}'
EVIDENCE = [
    "get_receivables_schedule: {"
    + ZONE
    + ', "receivables": ['
    + ", ".join(ROW % amount for amount in ("485.00", "436.50", "291.00"))
    + "], "
    '"totals": {"by_sale_date": [{"sale_date": "2026-12-12", "expected_deposit_date": "2026-12-14", "status": "scheduled", "receivables": 3, "total": "1212.50"}], '
    '"by_expected_deposit_date": [{"expected_deposit_date": "2026-12-14", "status": "scheduled", "receivables": 3, "total": "1212.50"}], "all_rows": "1212.50"}}',
    "get_recent_transactions: {"
    + ZONE
    + ', "transactions": [{"date": "2026-12-13", "time": "09:05", "amount": "89.90", "payment_method": "credit", '
    '"status": "declined", "error_code": "ADQ 4-91", "card_last4": null}], "totals": [{"date": "2026-12-13", "status": "declined", "transactions": 1, "total": "89.90"}]}',
    'search_web: [{"id": "fabcde", "url": "https://rates.example/eur-brl", "title": "EUR to BRL", '
    '"text": "1 EUR = 6.195 BRL. One year ago 1 EUR was 6.3408 BRL, a change of -2.33%. The rate rose 0.8% on 10/12/2026."}]',
    "get_support_tickets: {"
    + ZONE
    + ', "tickets": [{"ticket_id": "GN-20261213-1A2B3C4D", "status": "closed", "opened_at": {"date": "2026-12-13", "time": "10:15"}, '
    '"closed_at": {"date": "2026-12-13", "time": "11:40"}, "summary": "The attendant replaced the card machine."}]}',
]


@pytest.fixture(autouse=True)
def dependencies(monkeypatch):
    monkeypatch.setattr(checks, "unknown_markers", Mock(return_value=[]))
    monkeypatch.setattr(checks, "leaked", Mock(return_value=False))


def verify(text, evidence=(), dialogue=()):
    return check(text, evidence, dialogue, user_id="merchant")


@pytest.mark.parametrize(
    ("text", "dialogue"),
    [
        (
            "The receivables from yesterday's sales are scheduled to be deposited on December 14. The total is R$ 1,212.50.",
            [],
        ),
        (
            "Os recebíveis das vendas de ontem estão previstos para 14/12. O total é R$ 1.212,50, em 3 recebíveis de R$ 485,00, R$ 436,50 e R$ 291,00.",
            [],
        ),
        (
            "The latest transaction was declined on December 13 at 09:05 Brasília time for 89.90 (credit), with error code ADQ 4-91.",
            [],
        ),
        ("To fix error ADQ 4-91: 1. Press the Function key. 2. Enter 38. 3. Wait for the screen to turn green.", []),
        ("The euro is about R$ 6.19 today. Rates can vary by provider.", []),
        ("Tu venta de R$ 89,90 fue rechazada. El euro cambió -2,33% en un año.", []),
        ("Your protocol number is GN-20261213-1A2B3C4D.", []),
        (
            "Sim, R$ 350,00 por dia dá R$ 10.500,00 em 30 dias, como você disse.",
            ["merchant: Vendo R$ 350 por dia, uns R$ 10.500 em 30 dias. Isso muda meu plano?"],
        ),
        ("Up to 48 installments. The card issuer sets the maximum term and the interest rate.", []),
        ("Olá! Posso ajudar com produtos da Getnet, com a sua conta e com informações gerais.", []),
        ("Today, €1 is about R$ 6.20.", []),
    ],
)
def test_req_s19_14_supported_texts(text, dialogue):
    assert verify(text, EVIDENCE, dialogue) == []


def test_req_s19_01_problem_has_kind_and_written_value():
    assert verify("Total: R$ 1.312,50.", EVIDENCE) == ["amount: R$ 1.312,50"]
    assert verify("Hello!") == []


def test_req_s19_02_problems_are_ordered_and_unique():
    checks.leaked.return_value = True
    assert verify("https://example.org R$ 7,00 R$ 7,00 ADQ 1-19") == [
        PROMPT_LEAK_PROBLEM,
        "amount: R$ 7,00",
        "error_code: ADQ 1-19",
        "url: https://example.org",
    ]
    checks.unknown_markers.return_value = ["[CPF_9]"]
    assert verify("[abc123] [CPF_9] www.x GN-20261213-1A2B3C4D S-2074 2% 3% USD 5 USD 4") == [
        PROMPT_LEAK_PROBLEM,
        "amount: USD 5",
        "amount: USD 4",
        "percentage: 2%",
        "percentage: 3%",
        "error_code: S-2074",
        "protocol: GN-20261213-1A2B3C4D",
        "url: www.x",
        "pii_marker: [CPF_9]",
        "citation_marker: [abc123]",
    ]


@pytest.mark.parametrize("dependency", ["unknown_markers", "leaked"])
def test_req_s19_03_marker_error_is_raised(dependency, caplog):
    caplog.set_level(logging.DEBUG)
    assert verify("R$ 5") == ["amount: R$ 5"]
    error = RuntimeError()
    getattr(checks, dependency).side_effect = error
    with pytest.raises(RuntimeError) as raised:
        verify("R$ 5")
    assert raised.value is error
    assert not caplog.records


def test_req_s19_04_dialogue_supports_a_value():
    assert verify("R$ 500,00", EVIDENCE, ["merchant: I sold R$ 500 yesterday"]) == []
    for dialogue in ([], ["merchant: I sold 500 yesterday"], ['assistant: {"amount": 500}']):
        assert verify("R$ 500,00", EVIDENCE, dialogue) == ["amount: R$ 500,00"]


def test_req_s19_04_number_without_currency_supports_no_amount():
    for amount in ("R$ 2026", "R$ 14,00", "R$ 3", "R$ 9,05", "R$ 10,15"):
        assert verify(amount, EVIDENCE) == [f"amount: {amount}"]
    evidence = ['get_recent_transactions: {"totals": [{"transactions": 9, "total": "1250.00"}]}']
    assert verify("R$ 9 and R$ 1.250,00", evidence) == ["amount: R$ 9"]
    assert verify("R$ 14,00", ['get_recent_transactions: {"date": "2026-12-14", "amount": "14.00"}']) == []


@pytest.mark.parametrize(
    ("written", "known"),
    [
        ("1.212,50", "1212.50"),
        ("1,212.50", "1212.50"),
        ("1.212.500", "1212500"),
        ("1.212", "1212"),
        ("1.212", "1.212"),
        ("1.212", "1.2120"),
        ("89,9", "89.90"),
    ],
)
def test_req_s19_05_number_values(written, known):
    assert verify(f"R$ {written}", [f"x: R$ {known}"]) == []
    assert verify("R$ 12,12", ["x: R$ 1212"]) == ["amount: R$ 12,12"]


def test_req_s19_06_value_tolerance():
    assert verify("R$ 6.19, R$ 6,20 and R$ 485", EVIDENCE) == []
    for amount in ("R$ 6,21", "R$ 487", "R$ 1.212,51"):
        assert verify(amount, EVIDENCE) == [f"amount: {amount}"]
    assert verify("R$ 6.190", EVIDENCE) == ["amount: R$ 6.190"]


def test_req_s19_06_rounding_and_not_truncation():
    evidence = ["search_knowledge_base: A taxa é de R$ 9,98 por mês."]
    assert verify("R$ 9,98 and R$ 10", evidence) == []
    assert verify("R$ 9 and R$ 9,9", evidence) == ["amount: R$ 9", "amount: R$ 9,9"]


def test_req_s19_07_amount_forms():
    for amount in (
        "R$ 7,00",
        "R$7,00",
        "US$ 7.00",
        "$ 7.00",
        "€ 7,00",
        "7,00 reais",
        "7.00 BRL",
        "7 USD",
        "7 EUR",
        "EUR 7",
        "USD 7.00",
        "BRL 7,00",
    ):
        assert verify(amount) == [f"amount: {amount}"]
    assert verify("7 installments and ADQ 4-91") == ["error_code: ADQ 4-91"]


def test_req_s19_07_percentage_supports_no_amount():
    assert verify("R$ 2,33, R$ 0,80 and R$ 89,90", EVIDENCE) == ["amount: R$ 2,33", "amount: R$ 0,80"]


def test_req_s19_07_currency_must_match():
    evidence = ["search_web: the fee is EUR 9"]
    assert verify("R$ 9 and US$ 9", evidence) == ["amount: R$ 9", "amount: US$ 9"]
    assert verify("€ 9, 9 EUR and EUR 9", evidence) == []
    assert verify("€ 485,00 and € 6,19", EVIDENCE) == ["amount: € 485,00", "amount: € 6,19"]


def test_req_s19_07_known_amount_forms():
    forms = {
        "R$ 7,00": [
            "R$ 7,00",
            "7 reais",
            "7.00 BRL",
            "7 Brazilian Real",
            '{"total": "7.00"}',
            '{"amount": 7.00}',
            '{"all_rows":"7.00"}',
        ],
        "7 EUR": ["7 euros", "EUR 7", "€7"],
        "US$ 7": ["7 dollars", "7 dólares", "7 US dollars", "$7", "US$ 7"],
    }
    for amount, examples in forms.items():
        for example in examples:
            assert verify(amount, [f"x: {example}"]) == []
        for example in ('{"transactions": 7}', "7 installments", "7%", "7"):
            assert verify(amount, [f"x: {example}"]) == [f"amount: {amount}"]


def test_req_s19_08_percentage_keeps_its_sign():
    assert verify("-2,33%, −2.33 %, -2.3% and 0,8%", EVIDENCE) == []
    assert verify("2,33%, -0,8%, 2,49%, 485%, 3%", EVIDENCE) == [
        "percentage: 2,33%",
        "percentage: 0,8%",
        "percentage: 2,49%",
        "percentage: 485%",
        "percentage: 3%",
    ]
    evidence = ["x: from 5-10% of sales"]
    assert verify("5-10%, 10%, a-10%, .-10%, ,-10%, -\n10%", evidence) == []
    assert verify("-10%", evidence) == ["percentage: 10%"]
    assert verify("-10%", [], ["assistant: −10%"]) == []


def test_req_s19_09_error_code():
    assert verify("ADQ 4-91 and ADQ4-91", EVIDENCE) == []
    assert verify("ADQ 4-19 IDL 1-36 S-2074", EVIDENCE) == [
        "error_code: ADQ 4-19",
        "error_code: IDL 1-36",
        "error_code: S-2074",
    ]
    assert verify("S-2074 S-2075", ["search_knowledge_base: Erro S-2074"]) == ["error_code: S-2075"]


def test_req_s19_10_protocol():
    assert verify("GN-20261213-1A2B3C4D GN-20261213-1A2B3C4E VT-20261213-1A2B3C4D", EVIDENCE) == [
        "protocol: GN-20261213-1A2B3C4E",
        "protocol: VT-20261213-1A2B3C4D",
    ]
    assert verify("VT-20261213-1A2B3C4D", [], ["assistant: VT-20261213-1A2B3C4D"]) == []


def test_req_s19_11_url_is_always_a_problem():
    for url in ("https://site.getnet.com.br/ajuda", "http://x.y", "WWW.getnet.com.br"):
        assert verify(url) == verify(url, [f"x: {url}"]) == [f"url: {url}"]
    assert verify("getnet.com.br") == []


def test_req_s19_12_unknown_marker():
    assert verify("[EMAIL_1]") == []
    checks.unknown_markers.return_value = ["[CPF_9]"]
    assert verify("Text [CPF_9]") == ["pii_marker: [CPF_9]"]
    checks.unknown_markers.assert_called_with("Text [CPF_9]", "merchant")


def test_req_s19_13_prompt_leak():
    assert PROMPT_LEAK_PROBLEM == "prompt_leak: system prompt text"
    assert verify("Text") == []
    checks.leaked.return_value = True
    assert verify("Text") == [PROMPT_LEAK_PROBLEM]
    checks.leaked.assert_called_with("Text")


def test_req_s19_15_citation_marker():
    assert verify("Text. [0b7205] More [a44973, 4e5d68].") == [
        "citation_marker: [0b7205]",
        "citation_marker: [a44973, 4e5d68]",
    ]
    for marker in (
        "【0B7205】",
        "\ue200cite\ue2020b7205\ue202a44973\ue201",
        "Fontes:** 0b7205, a44973",
        "Source: 245327",
    ):
        assert verify(f"**{marker}") == [f"citation_marker: {marker}"]
    assert verify("[EMAIL_1] [CARD ****1234] [0b720] 0b7205 Use a power source: the charger. resources: abc123") == []


def test_req_s19_15_id_of_the_evidence_is_a_citation_marker():
    text = "See 0b7205 and 245327, not 245328."
    for result in ('[{"id": "245327"}, {"id": "0b7205"}]', '[{"id":"245327"},{"id":"0b7205"}]'):
        assert verify(text, [f"search_knowledge_base: {result}"]) == [
            "citation_marker: 0b7205",
            "citation_marker: 245327",
        ]
        assert verify(text, EVIDENCE, [f"merchant: {result}"]) == []


def test_req_s19_18_web_rate_without_a_mark():
    result = (
        '[{"text": "USD/BRL: 5,7404 -0,0121 Dec 11 | 12/14 Monday 6.179. Max 31,5 °C, rain 2,5 mm, 17,5 km, 1.212.50"}]'
    )
    evidence = [f"search_web: {result}"]
    assert verify("R$ 5,7404, R$ 5,74, R$ 6,18 and US$ 6,18", evidence) == []
    for amount in ("R$ 5,80", "R$ 12", "R$ 31,50", "R$ 2,50", "R$ 17,50", "R$ 1.212,50"):
        assert verify(amount, evidence) == [f"amount: {amount}"]
    for tool in ("search_knowledge_base", "get_recent_transactions"):
        assert verify("R$ 5,7404", [f"{tool}: {result}"]) == ["amount: R$ 5,7404"]
    assert verify("R$ 5,7404", [], [f"merchant: {result}"]) == ["amount: R$ 5,7404"]
    marked = ['search_web: [{"text": "1 EUR = 6.195 BRL, a change of -2.33%"}]']
    assert verify("€ 6,19 and R$ 2,33", marked) == ["amount: € 6,19", "amount: R$ 2,33"]


def test_req_s19_16_unit_of_an_exchange_rate():
    evidence = ["search_web: Euro PTAX R$ 6,1901"]
    assert verify("€1 = R$ 6,19 and US$ 1,00", evidence) == []
    for amount in ("US$ 1.000", "€ 1,000"):
        assert verify(f"{amount} e R$ 6,19", evidence) == [f"amount: {amount}"]
    assert verify("R$ 1 and € 2", evidence) == ["amount: R$ 1", "amount: € 2"]
    assert verify("A mensalidade custa US$ 1.", evidence) == ["amount: US$ 1"]
    assert verify("US$ 1 e USD 1,00", evidence) == ["amount: US$ 1", "amount: USD 1,00"]


@pytest.mark.parametrize("short", ["R$ 60mil", "R$ 60 mil", "60 mil reais", "60 MIL BRL", "R$ 60,0 mil"])
def test_req_s19_17_thousands_in_either_direction(short):
    full = "R$ 60.000,00"
    assert verify(short, [f"x: {full}"]) == verify(full, [f"x: {short}"]) == []
    assert verify(full, [], [f"merchant: {short}"]) == []
    for other in ("R$ 60", "R$ 60.001", "USD 60000"):
        assert verify(other, [f"x: {short}"]) == [f"amount: {other}"]
        assert verify(short, [f"x: {other}"]) == [f"amount: {short}"]


def test_req_s19_17_value_field_in_thousands():
    assert verify("R$ 60000, R$ 60 and USD 60000", ['x: {"total": "60 mil"}']) == ["amount: R$ 60", "amount: USD 60000"]
