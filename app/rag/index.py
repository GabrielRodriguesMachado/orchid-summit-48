from langchain_openai.decisions import OpenAIDecisions

from app.common import SearchResult


def search(query: str, *, client: OpenAIDecisions | None = None) -> SearchResult:
    raise NotImplementedError


def ingest() -> int:
    raise NotImplementedError
