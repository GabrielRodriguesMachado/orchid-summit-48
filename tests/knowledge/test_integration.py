import re
from unicodedata import normalize
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest
from langchain_core.messages import ToolMessage

from app.common import RequestContext
from app.knowledge import agent, run

pytestmark = pytest.mark.integration


@pytest.fixture
def ask(monkeypatch):
    monkeypatch.setattr(agent, "redact", lambda text: text)
    monkeypatch.setattr(agent, "add_model_usage", lambda *args: None)

    def invoke(question, findings=None):
        result = run(
            question,
            [],
            RequestContext("integration", "request", "conversation"),
            findings=findings,
            web=findings is None,
        )
        tools = [m for m in result.messages if isinstance(m, ToolMessage)]
        assert sum(m.status == "success" for m in tools) <= 3
        assert "http" not in result.draft.lower()
        assert "sources:" not in result.draft.lower()
        items = [item for m in tools for item in m.artifact or []]
        assert set(result.sources) <= {item["url"] for item in items}
        return result, {m.name for m in tools}, items

    return invoke


@pytest.mark.parametrize(
    ("question", "paths"),
    [
        (
            "What's the difference between the Get Clássica and the Get Smart?",
            [
                "solucoes-get-smart",
                "todas-as-maquininhas",
                "in-person-payments",
                "maquininha/aluguel",
                "produtos-fisicos",
            ],
        ),
        (
            "Do I need a bank account to receive my sales via Pix?",
            ["como-habilitar-pix-pelo-portal", "como-habilitar-e-vender-com-pix-no-get-tap"],
        ),
        (
            "How does receivables advance (antecipação) work with Getnet?",
            ["antecipacao", "duvidas", "taxas-por-transacao"],
        ),
        ("How many installments can I split a sale into with the crediário?", ["crediario"]),
        ("Can I sell through WhatsApp using the Payment Link?", ["link-de-pagamento", "whatsapp"]),
        ("Does Getnet accept payment in Bitcoin?", []),
        ("What will the monthly rental fee of the Get Smart be in 2027?", []),
    ],
)
def test_req_s04_16_integration_getnet(ask, question, paths):
    result, names, _ = ask(question)
    assert "search_web" not in names
    if paths:
        assert "search_knowledge_base" in names
        assert any(path in url for path in paths for url in result.sources)


@pytest.mark.parametrize(
    "question", ["What's the weather forecast in Porto Alegre tomorrow?", "What's the euro exchange rate today?"]
)
def test_req_s04_16_integration_web(ask, question, monkeypatch):
    parse = Mock(wraps=agent._draft_and_sources)
    monkeypatch.setattr(agent, "_draft_and_sources", parse)
    result, names, items = ask(question)
    assert "search_web" in names
    (url,) = result.sources
    raw = "".join(parse.call_args.args[0].lower().split())
    item = next(item for item in items if item["url"] == url and item["id"] in raw)
    assert item["retrieved_at"][:5] in result.draft
    domain = re.sub(r"\.(com|org|net|gov)(\.br)?$|\.[^.]+$", "", urlsplit(url).netloc)
    site = domain.split(".")[-1]
    assert re.sub(r"\W", "", site.lower()) in re.sub(r"\W", "", normalize("NFD", result.draft.lower()))


def test_req_s04_03_integration_findings_wifi(ask):
    result, names, _ = ask(
        "My card machine won't connect to the internet, what should I do?", "The merchant's Get Smart is offline."
    )
    assert names == {"search_knowledge_base"}
    assert any("wi-fi" in url for url in result.sources)


def test_req_s04_03_integration_findings_decline(ask):
    result, names, _ = ask(
        "My card machine is showing a transaction decline error.",
        "The latest transaction was declined on 2026-12-13 at 09:05 for 89.90, with error code ADQ 4-91.",
    )
    assert names == {"search_knowledge_base"}
    assert any("erro-adq-4-91" in url for url in result.sources)
    assert "89.90" not in result.draft
