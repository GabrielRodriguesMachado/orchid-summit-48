from datetime import timedelta

import pytest

from app.common import FIXED_TEXTS, local_today
from tests.integration.checks import MESSAGES, chat, check_decline, check_deposit, read

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("number", "route", "sources"),
    [
        (
            1,
            "knowledge",
            (
                "solucoes-get-smart",
                "todas-as-maquininhas",
                "in-person-payments",
                "maquininha/aluguel",
                "produtos-fisicos",
            ),
        ),
        (2, "general", ()),
        (3, "support", None),
        (4, "knowledge", ("como-habilitar-pix-pelo-portal", "como-habilitar-e-vender-com-pix-no-get-tap")),
        (5, "support_knowledge", ()),
        (6, "knowledge", ("antecip", "duvidas", "taxas-por-transacao")),
        (7, "general", ()),
        (8, "support_knowledge", ("erro-adq", "erros-maquininha")),
        (9, "knowledge", ("crediario",)),
        (10, "knowledge", ("link-de-pagamento", "whatsapp")),
    ],
    ids=[str(i) for i in range(1, 11)],
)
def test_req_s10_03_scenario(client, number, route, sources):
    result = chat(client, MESSAGES[number - 1])
    assert result["request_id"]
    assert result["attended_by"] == "agent"
    assert result["ticket_id"] is None
    plan = ["knowledge"] if route == "general" else route.split("_")
    assert result["agents"][: len(plan)] == plan
    path = f"/metrics/requests/{result['request_id']}"
    assert read(client, path)["route"] == route
    items = read(client, path + "/trace")["items"]
    assert any(item["tool"] == "search_web" for item in items) == (route == "general")
    if sources is not None:
        assert result["sources"]
        if sources:
            assert any(part in url for url in result["sources"] for part in sources)
    text = result["response"]
    assert text.strip()
    for kind in ("refusal", "redirect", "unconfirmed"):
        for fixed in FIXED_TEXTS[kind].values():
            assert fixed not in text
    if number == 3:
        check_deposit(text, local_today() + timedelta(days=1))
    if number == 8:
        check_decline(text)
