import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from hashlib import sha256
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import psycopg
import pytest
from langchain_openai.decisions import DecisionResponse, Predicate, PredicateAnswer, Usage
from psycopg import sql

from app.common import Chunk, connection, get_settings
from app.rag import index, ingest, search


def vector(x=1, y=0):
    return [x, y] + [0] * 1534


@pytest.fixture
def store(tmp_path, monkeypatch, unique_user_id):
    table = sql.Identifier(unique_user_id)
    monkeypatch.setattr(index, "TABLE", table)
    monkeypatch.setattr(index, "META_KEY", unique_user_id)
    monkeypatch.setattr(index, "SNAPSHOT", tmp_path)
    (tmp_path / "pages").mkdir()
    (tmp_path / "index.json").write_text("[]")
    embeddings = Mock()
    embeddings.embed_documents.side_effect = lambda texts: [vector() for _ in texts]
    embeddings.client.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(embedding=vector())], usage=SimpleNamespace(prompt_tokens=7)
    )
    monkeypatch.setattr(index, "OpenAIEmbeddings", Mock(return_value=embeddings))
    settings = replace(get_settings(), rag_min_relevance=0.5, rag_top_k=5, embedding_model="text-embedding-3-small")
    monkeypatch.setattr(index, "get_settings", lambda: settings)
    with connection() as conn:
        conn.execute(sql.SQL("CREATE TABLE {} (LIKE rag_chunks INCLUDING ALL)").format(table))
    try:
        yield embeddings
    finally:
        with connection() as conn:
            conn.execute(sql.SQL("DROP TABLE {}").format(table))
            conn.execute("DELETE FROM rag_meta WHERE key=%s", (unique_user_id,))


@pytest.fixture
def snapshot(store):
    pages = []
    for i in range(1, 8):
        name = f"{i:03}.html"
        pages.append({"file": name, "url": f"https://example.org/{i}", "title": "T", "collected_at": "2026-01-01"})
        (index.SNAPSHOT / "pages" / name).write_text(f"<p>{str(i) * 200}</p>")
    (index.SNAPSHOT / "index.json").write_text(json.dumps(pages))
    return pages


def state():
    with connection() as conn:
        rows = conn.execute(sql.SQL("SELECT url,content,xmin FROM {} ORDER BY url").format(index.TABLE)).fetchall()
        digest = conn.execute("SELECT value FROM rag_meta WHERE key=%s", (index.META_KEY,)).fetchone()
    return rows, digest[0]


def test_req_s03_09_snapshot_path_ignores_working_directory(monkeypatch, tmp_path, request):
    monkeypatch.chdir(tmp_path)
    assert index.SNAPSHOT == Path(index.__file__).resolve().parents[2] / "snapshot"
    request.getfixturevalue("snapshot")
    assert ingest() == 7
    assert state()[0][0][1] == "T\n" + "1" * 200
    (tmp_path / "pages/001.html").unlink()
    with pytest.raises(FileNotFoundError):
        ingest()


def test_req_s03_10_unchanged_snapshot_skips_ingest(snapshot, store, monkeypatch, caplog):
    assert ingest() == 7
    before = state()
    with caplog.at_level(logging.INFO, logger=index.__name__):
        assert ingest() == 7
    assert (caplog.records[-1].message, caplog.records[-1].chunks) == ("rag_ingest_unchanged", 7)
    assert state() == before
    assert store.embed_documents.call_count == 1
    path = index.SNAPSHOT / "pages/001.html"
    path.write_bytes(path.read_bytes().replace(b"1", b"x", 1))
    ingest()
    assert store.embed_documents.call_count == 2
    monkeypatch.setattr(index, "CHUNKER_VERSION", "changed")
    ingest()
    assert store.embed_documents.call_count == 3
    settings = replace(index.get_settings(), embedding_model="other")
    monkeypatch.setattr(index, "get_settings", lambda: settings)
    ingest()
    assert store.embed_documents.call_count == 4


def test_req_s03_11_ingest_replaces_rows_and_stores_hash(snapshot, store, caplog):
    with caplog.at_level(logging.INFO, logger=index.__name__):
        assert ingest() == 7
    record = caplog.records[-1]
    assert (record.message, record.pages, record.skipped, record.repeated_lines, record.chunks) == (
        "rag_ingested",
        7,
        0,
        0,
        7,
    )
    path = index.SNAPSHOT / "index.json"
    data = b"structure-3\ntext-embedding-3-small\n" + path.read_bytes()
    data += b"".join((index.SNAPSHOT / "pages" / p["file"]).read_bytes() for p in snapshot)
    assert state()[1] == sha256(data).hexdigest()
    removed = snapshot.pop()
    path.write_text(json.dumps(snapshot))
    page = index.SNAPSHOT / "pages/001.html"
    page.write_text("<p>" + "new " * 60 + "</p>")
    assert ingest() == 6
    before = state()
    assert before[0][0][1] == "T\n" + ("new " * 60).strip()
    assert removed["url"] not in [row[0] for row in before[0]]
    page.write_text("<p>" + "bad " * 60 + "</p>")
    store.embed_documents.side_effect = lambda texts: [[1, 2, 3] for _ in texts]
    with pytest.raises(psycopg.DataError):
        ingest()
    assert state() == before


def insert(texts):
    with connection() as conn:
        conn.cursor().executemany(
            sql.SQL("""
        INSERT INTO {} (chunk_id,content,url,title,collected_at,embedding,config)
        VALUES (%s,%s,%s,'Title','2026-01-01',%s::vector,%s)
        """).format(index.TABLE),
            [
                (UUID(int=i), text, f"https://example.org/{i}", str(values), config)
                for i, (text, values, config) in enumerate(texts)
            ],
        )


@pytest.fixture
def candidates(store):
    insert([(letter, vector(), "portuguese") for letter in "ABC"])


def decisions(*scores):
    client = Mock()
    client.invoke.return_value = DecisionResponse(
        model="gpt-6-luna",
        answers={str(i): PredicateAnswer(type="predicate", probability=p) for i, p in enumerate(scores)},
        usage=Usage(input_tokens=11, output_tokens=2),
    )
    return client


def texts(query, *scores):
    return [chunk.text for chunk in search(query, client=decisions(*scores)).chunks]


def set_limit(monkeypatch, limit):
    settings = replace(index.get_settings(), rag_top_k=limit)
    monkeypatch.setattr(index, "get_settings", lambda: settings)


def test_req_s03_12_candidates_join_dense_and_lexical(store, monkeypatch):
    set_limit(monkeypatch, 3)
    insert(
        [
            ("Erro ADQ 1-06", vector(1, 0.1), "portuguese"),
            ("C", vector(0, 1), "portuguese"),
            ("D", vector(-1, 0), "portuguese"),
            ("Erro ADQ 1-07", vector(), "portuguese"),
        ]
    )
    assert texts("erro 1-06", 1, 1, 1, 1) == ["Erro ADQ 1-06", "Erro ADQ 1-07", "C"]
    assert texts("other", 1, 1, 1, 1) == ["Erro ADQ 1-07", "Erro ADQ 1-06", "C"]


def test_req_s03_12_lexical_score_uses_the_language_of_the_chunk(store, monkeypatch):
    set_limit(monkeypatch, 1)
    en = "The bookings of travellers"
    pt = "Reservas dos viajantes"
    insert([(en, vector(), "portuguese"), (pt, vector(), "portuguese"), (en, vector(), "english")])
    assert [c.url for c in search("booking for a traveller", client=decisions(1)).chunks] == ["https://example.org/2"]
    assert texts("reserva do viajante", 1) == [pt]
    with connection() as conn:
        conn.execute(sql.SQL("UPDATE {} SET config='portuguese'").format(index.TABLE))
    assert [c.url for c in search("booking for a traveller", client=decisions(1)).chunks] == ["https://example.org/0"]


def test_req_s03_13_filter_request(store):
    client = decisions(1, 1, 1)
    empty = search("query", client=client)
    client.invoke.assert_not_called()
    assert empty.chunks == [] and len(empty.usage) == 1
    insert([(letter, vector(), "portuguese") for letter in "ABC"])
    search("query", client=client)
    client.invoke.assert_called_once()
    request = client.invoke.call_args.args[0]
    assert request["input"] == "query"
    assert list(request["questions"]) == ["0", "1", "2"]
    for key, letter in enumerate("ABC"):
        question = request["questions"][str(key)]
        assert isinstance(question, Predicate)
        assert question.instructions.endswith("Passage:\n" + letter)


def test_req_s03_14_threshold_and_missing_answers(store, monkeypatch):
    insert([(letter, vector(), "portuguese") for letter in "ABCD"])
    assert texts("query", 0.5, 0.49, 0.9) == ["C", "A"]
    settings = replace(index.get_settings(), rag_min_relevance=0.9)
    monkeypatch.setattr(index, "get_settings", lambda: settings)
    assert texts("query", 0.5, 0.49, 0.9) == ["C"]


def test_req_s03_15_kept_chunks_by_probability(candidates):
    assert texts("query", 0.6, 0.9, 0.6) == ["B", "A", "C"]


def test_req_s03_16_result_and_usage(candidates, store):
    result = search("query", client=decisions(1))
    store.client.create.assert_called_once_with(model="text-embedding-3-small", input="query")
    assert result.chunks == [Chunk("A", "https://example.org/0", "Title", date(2026, 1, 1))]
    assert [(u.model, u.input_tokens, u.output_tokens) for u in result.usage] == [
        ("text-embedding-3-small", 7, 0),
        ("gpt-6-luna", 11, 2),
    ]
    assert all(u.latency_ms >= 0 for u in result.usage)


def test_req_s03_17_errors_propagate_and_log_has_no_query(candidates, store, caplog):
    caplog.set_level(logging.INFO, logger=index.__name__)
    query = "private search"
    search(query, client=decisions(1))
    record = caplog.records[-1]
    assert (record.message, record.candidates, record.kept) == ("rag_search", 3, 1)
    client = decisions()
    client.invoke.side_effect = RuntimeError("filter")
    with pytest.raises(RuntimeError, match="filter"):
        search(query, client=client)
    store.client.create.return_value.data[0].embedding = [1, 2, 3]
    with pytest.raises(psycopg.DataError):
        search(query, client=client)
    store.client.create.side_effect = RuntimeError("embedding")
    with pytest.raises(RuntimeError, match="embedding"):
        search(query, client=client)
    assert all(query not in str(vars(r)) for r in caplog.records)


def test_req_s03_18_default_clients_use_configured_timeout_and_one_retry(candidates, monkeypatch):
    settings = replace(index.get_settings(), embedding_model="other", model_timeout_seconds=7)
    monkeypatch.setattr(index, "get_settings", lambda: settings)
    factory = Mock(return_value=decisions(1))
    monkeypatch.setattr(index, "OpenAIDecisions", factory)
    search("query")
    index.OpenAIEmbeddings.assert_called_once_with(model="other", timeout=7, max_retries=1)
    factory.assert_called_once_with(model="gpt-6-luna", timeout=7, max_retries=1)


def test_req_s03_18_parallel_first_searches(candidates):
    barrier = Barrier(8)

    def run(_):
        client = decisions(1, 1, 1)
        barrier.wait(timeout=10)
        return search("query", client=client).chunks

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(run, range(16)))
    assert [c.text for c in results[0]] == list("ABC")
    assert results == [results[0]] * 16
