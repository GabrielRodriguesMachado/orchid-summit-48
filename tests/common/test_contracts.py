import re
import tomllib
from importlib import import_module
from pathlib import Path
from string import Formatter
from typing import get_args

import pytest
import yaml

from app.common import FIXED_TEXTS, PLANS, FixedKind, Language, Route

PROJECT = tomllib.loads(Path("pyproject.toml").read_text())
SPEC = Path("specs/S00-contracts-and-skeleton.md").read_text()


def test_req_s00_01_every_dependency_is_pinned():
    for dep in PROJECT["project"]["dependencies"] + PROJECT["dependency-groups"]["dev"]:
        assert re.fullmatch(r"[^=]+==[\d.]+", dep)


def test_req_s00_02_every_package_has_one_layer():
    layers, cycles = PROJECT["tool"]["importlinter"]["contracts"]
    assert cycles["type"] == "acyclic_siblings" and layers["exhaustive"]
    names = [name for line in layers["layers"] for name in line.split(" | ")]
    packages = {p.parent.name for p in Path("app").glob("*/__init__.py")}
    assert sorted(names) == sorted(packages | {"cli", "main"})


def test_req_s00_10_env_example_lists_every_setting():
    example = Path(".env.example").read_text()
    table = SPEC.split("### Settings")[1].split("The pools")[0]
    for name in re.findall(r"`([A-Z_]+)`", table):
        assert name in example
    for name in ("AUTH_PRIVATE_KEY", "AUTH_PUBLIC_KEY", "PII_ENCRYPTION_KEY", "METRICS_TOKEN"):
        assert [line for line in example.splitlines() if name in line] == [
            next(line for line in example.splitlines() if "python -m app.cli keys" in line)
        ]
    for name in ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "ANTHROPIC_API_KEY"):
        assert f"# {name}=" in example
    for name, value in re.findall(r"^\| `(\w+)` \| `([^`]+)`", table, re.M):
        assert f"{name}={value}" in example.splitlines()


def test_req_s00_11_db_service_contract():
    compose = yaml.safe_load(Path("docker-compose.yml").read_text())
    assert compose["name"] == "getnet-support-agents"
    assert "db-data" in compose["volumes"]
    db = compose["services"]["db"]
    assert db["image"] == "pgvector/pgvector:0.8.7-pg17"
    assert db["command"] == "postgres -c max_connections=200"
    assert db["environment"] == dict.fromkeys(["POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"], "getnet")
    assert db["ports"] == ["127.0.0.1:5433:5432"]
    assert db["volumes"] == ["db-data:/var/lib/postgresql/data"]
    assert db["healthcheck"] == dict(
        test="CMD pg_isready -h 127.0.0.1 -U getnet -d getnet".split(), interval="1s", timeout="3s", retries=30
    )


def test_req_s00_47_packages_export_interface_names():
    public = SPEC.split("### Public names")[1].split("```python")[1].split("```")[0]
    for package, body in re.findall(r"^# app\.(\w+)\n(.*?)(?=^# app\.)", public, re.M | re.S):
        expected = re.findall(r"^(?:(?:async )?def |class )?(\w+)(?=[: (])", body, re.M)
        module = import_module("app." + package)
        assert sorted(module.__all__) == sorted(expected)
        assert all(hasattr(module, name) for name in expected)


def test_req_s00_57_fixed_texts_and_plans_are_complete():
    assert PLANS.keys() == set(get_args(Route))
    assert FIXED_TEXTS.keys() == set(get_args(FixedKind))
    for kind, texts in FIXED_TEXTS.items():
        assert texts.keys() == set(get_args(Language))
        for language, text in texts.items():
            assert text == EXPECTED[kind][language]
            values = {name: 1 for _, name, _, _ in Formatter().parse(text) if name}
            assert not re.search("[{}]", text.format(**values))
            for key in values:
                with pytest.raises(KeyError):
                    text.format(**{k: v for k, v in values.items() if k != key})


EXPECTED = {
    "refusal": {
        "pt": "Não posso ajudar com este pedido. Posso responder a perguntas sobre produtos e serviços da Getnet e ajudar com a sua própria conta.",
        "en": "I can't help with this request. I can answer questions about Getnet products and services and help with your own account.",
        "es": "No puedo ayudar con esta solicitud. Puedo responder preguntas sobre los productos y servicios de Getnet y ayudarte con tu propia cuenta.",
    },
    "redirect": {
        "pt": "Não posso ajudar com este pedido. Posso responder a perguntas sobre produtos e serviços da Getnet, ajudar com a sua própria conta e consultar informações gerais, como clima ou câmbio.",
        "en": "I can't help with this request. I can answer questions about Getnet products and services, help with your own account and look up general information such as weather or exchange rates.",
        "es": "No puedo ayudar con esta solicitud. Puedo responder preguntas sobre los productos y servicios de Getnet, ayudarte con tu propia cuenta y consultar información general, como el clima o el tipo de cambio.",
    },
    "unconfirmed": {
        "pt": "Não consegui confirmar esta resposta com as informações que tenho, e prefiro não passar uma informação errada. Se quiser, posso transferir você para um atendente humano.",
        "en": "I could not confirm this answer with the information I have, so I prefer not to give you a wrong one. I can transfer you to a human attendant if you want.",
        "es": "No pude confirmar esta respuesta con la información que tengo, y prefiero no darte una información equivocada. Si quieres, puedo transferirte a un agente humano.",
    },
    "handoff_offer": {
        "pt": "Se quiser falar com um atendente humano, peça para eu transferir você.",
        "en": "If you would like to speak to a human attendant, ask me to transfer you.",
        "es": "Si quieres hablar con un agente humano, pídeme que te transfiera.",
    },
    "clarify": {
        "pt": "Pode dizer com outras palavras o que você precisa?",
        "en": "Could you tell me in other words what you need?",
        "es": "¿Puedes decirme con otras palabras qué necesitas?",
    },
    "partial_answer": {
        "pt": "Não consegui responder a uma parte da sua pergunta.",
        "en": "I could not answer part of your question.",
        "es": "No pude responder a una parte de tu pregunta.",
    },
    "handoff_opened": {
        "pt": "Um atendente humano vai continuar esta conversa. Seu protocolo é {ticket_id}. Suas próximas mensagens vão para o atendente. Se nenhum atendente responder em {hours} horas, o protocolo expira e o assistente volta a responder às suas mensagens.",
        "en": "A human attendant will continue this conversation. Your protocol is {ticket_id}. Your next messages go to the attendant. If no attendant answers within {hours} hours, the request expires and the assistant answers your messages again.",
        "es": "Un agente humano continuará esta conversación. Tu protocolo es {ticket_id}. Tus próximos mensajes irán al agente. Si ningún agente responde en {hours} horas, el protocolo expira y el asistente vuelve a responder tus mensajes.",
    },
    "handoff_ack": {
        "pt": "Sua mensagem foi entregue ao atendente humano. Para encerrar o atendimento humano, diga “Quero voltar ao assistente”.",
        "en": "Your message was delivered to the human attendant. To end human support, say “Send me back to the bot”.",
        "es": "Tu mensaje fue entregado al agente humano. Para terminar la atención humana, di “Quiero volver al asistente”.",
    },
    "handoff_closed": {
        "pt": "O atendimento humano do protocolo {ticket_id} foi encerrado. O assistente voltou a responder às suas mensagens.",
        "en": "The human service of protocol {ticket_id} has ended. The assistant answers your messages again.",
        "es": "La atención humana del protocolo {ticket_id} ha terminado. El asistente vuelve a responder tus mensajes.",
    },
    "ticket_expired": {
        "pt": "O protocolo {ticket_id} expirou, porque nenhum atendente escreveu nas últimas {hours} horas. O assistente voltou a responder às suas mensagens. Se ainda precisar, peça um atendente humano.",
        "en": "Your request {ticket_id} for a human attendant expired, because no attendant wrote in the last {hours} hours. The assistant answers your messages again. Ask for a human attendant if you still need one.",
        "es": "Tu protocolo {ticket_id} para un agente humano expiró, porque ningún agente escribió en las últimas {hours} horas. El asistente vuelve a responder tus mensajes. Pide un agente humano si aún lo necesitas.",
    },
    "action_proposed": {
        "pt": "Você confirma o pedido de visita técnica? Responda sim para confirmar ou não para cancelar. Nada é agendado antes da sua confirmação, e esta proposta expira em {minutes} minutos.",
        "en": "Do you confirm the request for a technical visit? Reply yes to confirm or no to cancel. Nothing is scheduled before your confirmation, and this proposal expires in {minutes} minutes.",
        "es": "¿Confirmas la solicitud de visita técnica? Responde sí para confirmar o no para cancelar. Nada se agenda antes de tu confirmación, y esta propuesta expira en {minutes} minutos.",
    },
    "action_done": {
        "pt": "Seu pedido de visita técnica foi registrado. Seu protocolo é {protocol}.",
        "en": "Your request for a technical visit was registered. Your protocol is {protocol}.",
        "es": "Tu solicitud de visita técnica fue registrada. Tu protocolo es {protocol}.",
    },
    "action_declined": {
        "pt": "O pedido de visita técnica foi cancelado. Nada foi agendado.",
        "en": "The request for a technical visit was cancelled. Nothing was scheduled.",
        "es": "La solicitud de visita técnica fue cancelada. No se agendó nada.",
    },
    "action_expired": {
        "pt": "A proposta de visita técnica expirou, então nada foi agendado. Peça de novo se ainda precisar da visita.",
        "en": "The proposal of a technical visit expired, so nothing was scheduled. Ask again if you still need the visit.",
        "es": "La propuesta de visita técnica expiró, así que no se agendó nada. Pídela de nuevo si aún necesitas la visita.",
    },
}
