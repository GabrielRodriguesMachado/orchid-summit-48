import json
import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.rag import ingest, search


@pytest.mark.integration
def test_req_s03_11_real_snapshot_gives_388_chunks(caplog):
    assert ingest() == 388
    with caplog.at_level(logging.INFO):
        assert ingest() == 388
    assert "rag_ingest_unchanged" in caplog.messages


@pytest.mark.integration
def test_req_s03_14_retrieval_set():
    ingest()
    path = Path(__file__).resolve().parents[2] / "evaluation/retrieval.jsonl"
    cases = [json.loads(line) for line in path.read_text().splitlines()]
    hits = Counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = pool.map(search, (case["query"] for case in cases))
        for case, result in zip(cases, results, strict=True):
            assert len(result.chunks) <= 5
            kind = case.get("kind", "question")
            if kind in ("unrelated", "uncovered"):
                hits[kind] += not result.chunks
            else:
                hits[kind] += any(fragment in chunk.url for chunk in result.chunks for fragment in case["expected"])
    assert hits >= Counter(question=43, error_code=41, keyword=30, unrelated=11, uncovered=11)
