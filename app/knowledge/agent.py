import json
import os
import re
from collections.abc import Sequence
from hashlib import sha256
from time import perf_counter
from typing import cast

import httpx
from langchain.agents import create_agent
from langchain.agents.middleware import ToolCallLimitMiddleware
from langchain.agents.middleware.types import InputAgentState
from langchain.tools import ToolRuntime, tool
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI

from app.common import (
    AgentResult,
    RequestContext,
    get_logger,
    get_settings,
    guard_prompt,
    local_now,
    local_today,
    tool_failure,
)
from app.metrics import add_model_usage
from app.pii import redact
from app.rag import search

from .prompts import AFTER_SUPPORT, NO_PASSAGE, SYSTEM_PROMPT, WEB_RULE

ITEM_ID = r"[0-9a-f]{6}"
MARKER = re.compile(rf"(?i)[ \t]*[\[【\ue200](?:cite\ue202)?{ITEM_ID}(?:[, \ue202]+{ITEM_ID})*[\]】\ue201]")


def _item_id(url: str, text: str) -> str:
    return sha256((url + text).encode()).hexdigest()[:6]


@tool(response_format="content_and_artifact")
def search_knowledge_base(query: str, runtime: ToolRuntime[RequestContext]) -> tuple[str, list[dict[str, str]]]:
    """Search the Getnet help center and product pages. Returns passages with their source URL."""
    try:
        result = search(query)
        for usage in result.usage:
            add_model_usage("knowledge.search", usage.model, usage.input_tokens, usage.output_tokens, usage.latency_ms)
        items = [
            {
                "id": _item_id(chunk.url, chunk.text),
                "url": chunk.url,
                "title": chunk.title,
                "text": chunk.text,
                "collected_at": chunk.collected_at.isoformat(),
            }
            for chunk in result.chunks
        ]
        return json.dumps(items, ensure_ascii=False) if items else NO_PASSAGE, items
    except Exception as error:
        raise tool_failure("search_knowledge_base", error, runtime.context.request_id) from None


def _web_client() -> httpx.Client:
    return httpx.Client(timeout=get_settings().web_search_timeout_seconds)


def _web_text(text: str) -> str:
    return redact(re.sub(r"\[((?:CPF|CNPJ|EMAIL|PHONE)_\d+)\]", r"(\1)", text))


@tool(response_format="content_and_artifact")
def search_web(query: str, runtime: ToolRuntime[RequestContext]) -> tuple[str, list[dict[str, str]]]:
    """Search the public web for questions that are not about Getnet, such as weather, news or exchange rates."""
    try:
        with _web_client() as client:
            start = perf_counter()
            response = client.post(
                "https://api.tavily.com/search",
                headers={"Authorization": f"Bearer {os.environ['TAVILY_API_KEY']}"},
                json={"query": query, "max_results": 5, "search_depth": "basic"},
            )
            elapsed = int((perf_counter() - start) * 1000)
            if response.status_code != 200:
                raise httpx.HTTPStatusError("Unexpected search status", request=response.request, response=response)
        add_model_usage("knowledge.web_search", "tavily-search", 0, 0, elapsed)
        retrieved_at = local_now().strftime("%H:%M Brasília time")
        items = []
        for result in response.json()["results"]:
            url = result["url"]
            text = _web_text(result["content"])
            items.append(
                {
                    "id": _item_id(url, text),
                    "url": url,
                    "title": _web_text(result["title"]),
                    "text": text,
                    "retrieved_at": retrieved_at,
                }
            )
        return json.dumps(items, ensure_ascii=False), items
    except Exception as error:
        raise tool_failure("search_web", error, runtime.context.request_id) from None


search_knowledge_base.handle_tool_error = True
search_web.handle_tool_error = True


def _draft_and_sources(text: str, urls: dict[str, str]) -> tuple[str, list[str]]:
    text = text.rstrip()
    line = re.search(r"(?i)\**\bsources:([^\n]*)\Z", text)
    if line:
        text = text[: line.start()]
    ids = []

    def collect(match: re.Match[str]) -> str:
        ids.extend(re.findall(ITEM_ID, match[0].lower()))
        return ""

    text = MARKER.sub(collect, text)
    if urls:
        word = rf"\b(?:{'|'.join(urls)})\b"
        group = rf"{word}(?:[ \t]*,[ \t]*{word})*"
        label = r"\**\b(?:sources?|fontes?|fuentes?)\b\**:?\**[ \t]*"
        text = re.sub(rf"(?i)[ \t]*(?:{label}{group}\.?|{group})", collect, text)
    text = re.sub(r"[ \t]*\[\d{1,2}\]", "", text)
    if line:
        ids.extend(re.findall(ITEM_ID, "".join(line[1].lower().split())))
    sources = [urls[key] for key in ids if key in urls]
    if not line and not sources:
        sources = list(urls.values())
    return text.rstrip(), list(dict.fromkeys(sources))


def run(
    message: str,
    history: Sequence[BaseMessage],
    context: RequestContext,
    *,
    findings: str | None = None,
    web: bool = True,
    model: BaseChatModel | None = None,
) -> AgentResult:
    start = perf_counter()
    if model is None:
        settings = get_settings()
        model = ChatOpenAI(model=settings.chat_model, timeout=settings.model_timeout_seconds, max_retries=1)
    prompt = SYSTEM_PROMPT if web else SYSTEM_PROMPT.replace(WEB_RULE + "\n", "")
    agent = create_agent(
        model,
        tools=[search_knowledge_base, search_web] if web else [search_knowledge_base],
        context_schema=RequestContext,
        system_prompt=guard_prompt(prompt.format(today=local_today().isoformat())),
        middleware=[ToolCallLimitMiddleware(run_limit=3, exit_behavior="continue")],
    )
    if findings is not None:
        message = AFTER_SUPPORT.format(message=message, findings=findings)
    inputs = [m.model_copy() for m in history]
    inputs.append(HumanMessage(message))
    messages = agent.invoke(cast(InputAgentState, {"messages": inputs}), context=context)["messages"][len(inputs) :]
    tools = [m for m in messages if isinstance(m, ToolMessage)]
    urls = {item["id"]: item["url"] for m in tools for item in m.artifact or []}
    draft, sources = _draft_and_sources(messages[-1].text, urls)
    messages[-1] = messages[-1].model_copy(update={"content": draft})
    get_logger(__name__).info(
        "knowledge_run",
        extra={
            "tools": [m.name for m in tools],
            "source_count": len(sources),
            "duration_ms": int((perf_counter() - start) * 1000),
        },
    )
    return AgentResult(draft, ["knowledge"], sources, None, messages)
