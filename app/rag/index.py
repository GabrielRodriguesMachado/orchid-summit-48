import json
from collections import Counter
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from bs4 import BeautifulSoup, Comment, Tag
from langchain_openai import OpenAIEmbeddings
from langchain_openai.decisions import OpenAIDecisions, Predicate, Question
from psycopg import sql

from app.common import Chunk, ModelUsage, SearchResult, connection, get_logger, get_settings

from .prompts import RELEVANCE

CHUNK_CHARS = 1200
PREFIX_CHARS = 400
CHUNKER_VERSION = "structure-3"
META_KEY = "rag_snapshot_hash"
FILTER_MODEL = "gpt-6-luna"
BLOCK_TAGS = (
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "p",
    "li",
    "td",
    "th",
    "dt",
    "dd",
    "summary",
    "blockquote",
    "figcaption",
    "button",
    "label",
    "div",
    "section",
    "article",
)
TITLE_CLASS_WORDS = ("bold", "title", "titulo", "heading")

SNAPSHOT = Path(__file__).resolve().parents[2] / "snapshot"
TABLE = sql.Identifier("rag_chunks")
logger = get_logger(__name__)
CANDIDATES = sql.SQL("""
WITH terms AS (
    SELECT DISTINCT config, lexeme
    FROM unnest(ARRAY['portuguese', 'english']::regconfig[]) AS config
    CROSS JOIN LATERAL unnest(to_tsvector(config, %(query)s))
), stats AS (
    SELECT count(*) AS chunks, avg(length(lexemes)) AS mean_size FROM {table}
), matches AS (
    SELECT chunk.chunk_id, word.lexeme, cardinality(word.positions) AS frequency, length(chunk.lexemes) AS size
    FROM {table} AS chunk CROSS JOIN LATERAL unnest(chunk.lexemes) AS word JOIN terms USING (config, lexeme)
), weights AS (
    SELECT lexeme, ln(1 + (stats.chunks - count(*) + 0.5) / (count(*) + 0.5)) AS idf
    FROM matches CROSS JOIN stats
    GROUP BY lexeme, stats.chunks
), lexical AS (
    SELECT chunk_id,
           sum(idf * frequency * 2.2 / (frequency + 1.2 * (0.25 + 0.75 * size / stats.mean_size))) AS score
    FROM matches JOIN weights USING (lexeme) CROSS JOIN stats
    GROUP BY chunk_id
), scored AS (
    SELECT chunk.chunk_id,
           1 - (chunk.embedding <=> %(vector)s::vector) AS dense,
           coalesce(lexical.score, 0) AS lexical
    FROM {table} AS chunk LEFT JOIN lexical USING (chunk_id)
), bounds AS (
    SELECT min(dense) AS dense_low, max(dense) AS dense_high, min(lexical) AS lexical_low, max(lexical) AS lexical_high
    FROM scored
)
SELECT chunk.content, chunk.url, chunk.title, chunk.collected_at
FROM scored CROSS JOIN bounds JOIN {table} AS chunk USING (chunk_id)
ORDER BY 0.5 * coalesce((dense - dense_low) / nullif(dense_high - dense_low, 0), 0)
       + 0.5 * coalesce((lexical - lexical_low) / nullif(lexical_high - lexical_low, 0), 0) DESC,
         chunk.chunk_id
LIMIT %(limit)s
""")

type Line = tuple[int, str]


def _tables(soup: BeautifulSoup) -> None:
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not rows or not rows[0].find("th"):
            continue
        labels = [
            cell.get_text(" ", strip=True)
            for cell in rows[0].find_all(("th", "td"))
            for _ in range(int(str(cell.get("colspan", "1"))))
        ]
        for row in rows[1:]:
            values = [cell.get_text(" ", strip=True) for cell in row.find_all(("th", "td"))]
            if len(values) != len(labels):
                continue
            if row.select_one("th, .o-table-tax-calc__subheader"):
                labels = [f"{label} {value}".strip() for label, value in zip(labels, values)]
                row.decompose()
            else:
                line = soup.new_tag("p")
                line.string = " | ".join(f"{label.rstrip(':')}: {value}" for label, value in zip(labels, values))
                row.replace_with(line)
        rows[0].decompose()
    for item in soup.select(".table-item-ca, .pricing-table-ca p, .product-card .product-info"):
        item.string = " | ".join(
            child.get_text(" ", strip=True) for child in item.find_all(recursive=False) if child.name != "br"
        )


def _level(block: Tag, text: str, bold: bool) -> int:
    headings = BLOCK_TAGS[:6]
    heading = block if block.name in headings else block.find_parent(headings)
    if heading:
        return int(heading.name[1])
    classes = str(block.get("class", "")).lower()
    if (
        len(text) <= 80
        and not text.endswith((":", ".", ";", ","))
        and (bold or any(word in classes for word in TITLE_CLASS_WORDS))
    ):
        return 7
    return 0


def _lines(html: str) -> list[Line]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.select("script, style, noscript"):
        tag.decompose()
    _tables(soup)
    groups = []
    for node in soup.find_all(string=True):
        if isinstance(node, Comment) or not node.strip():
            continue
        block = node.find_parent(BLOCK_TAGS)
        if block is None:
            continue
        if not groups or block is not groups[-1][0]:
            groups.append((block, []))
        groups[-1][1].append(node)
    lines = []
    for block, nodes in groups:
        text = " ".join(" ".join(nodes).split())
        bold = all(node.find_parent(("strong", "b")) for node in nodes)
        lines.append((_level(block, text, bold), text))
    return lines


def _pieces(text: str, limit: int) -> Iterator[str]:
    while len(text) > limit:
        cut = text.rfind(" ", 0, limit)
        if cut < 0:
            cut = limit
        yield text[:cut]
        text = text[cut:].lstrip()
    yield text


def _chunks(title: str, lines: list[Line]) -> list[str]:
    path = {}
    prefix = title[:PREFIX_CHARS]
    chunks = []
    body = ""
    for level, text in lines:
        if level:
            if body:
                chunks.append(prefix + body)
                body = ""
            path = {k: v for k, v in path.items() if k < level}
            path[level] = text
            prefix = " > ".join(dict.fromkeys([title, *path.values()]))[:PREFIX_CHARS]
            continue
        for piece in _pieces(text, CHUNK_CHARS - len(prefix) - 1):
            if body and len(prefix) + len(body) + 1 + len(piece) > CHUNK_CHARS:
                chunks.append(prefix + body)
                body = ""
            body += "\n" + piece
    if body:
        chunks.append(prefix + body)
    joined = []
    for chunk in chunks:
        if joined and len(joined[-1]) + len(chunk) + 1 <= CHUNK_CHARS:
            suffix = (
                chunk.removeprefix(title + " > ")
                if chunk.startswith(title + " > ")
                else chunk.removeprefix(title + "\n")
            )
            joined[-1] += "\n" + suffix
        else:
            joined.append(chunk)
    return joined


def _rows(pages: list[dict[str, str]], documents: list[bytes]):
    kept = []
    counts = Counter()
    for page, document in zip(pages, documents, strict=True):
        lines = _lines(document.decode())
        if sum(len(text) + 1 for _, text in lines) >= 200:
            kept.append((page, lines))
            counts.update({text for _, text in lines})
    repeated = {text for text, count in counts.items() if count * 5 >= len(kept)}
    rows = []
    skipped = len(pages) - len(kept)
    for page, lines in kept:
        lines = [(level, text) for level, text in lines if text not in repeated]
        if sum(len(text) + 1 for level, text in lines if not level) < 200:
            skipped += 1
            continue
        url, title = page["url"], page["title"]
        config = "english" if urlsplit(url).path.split("/")[1:2] == ["en"] else "portuguese"
        for i, content in enumerate(_chunks(title, lines)):
            rows.append((uuid5(NAMESPACE_URL, f"{url}#{i}"), url, title, content, page["collected_at"], config))
    return rows, skipped, len(repeated)


def _embeddings() -> OpenAIEmbeddings:
    settings = get_settings()
    return OpenAIEmbeddings(model=settings.embedding_model, timeout=settings.model_timeout_seconds, max_retries=1)


def _vector(values: list[float]) -> str:
    return "[" + ",".join(str(float(v)) for v in values) + "]"


def ingest() -> int:
    index = (SNAPSHOT / "index.json").read_bytes()
    pages = json.loads(index)
    digest = sha256(f"{CHUNKER_VERSION}\n{get_settings().embedding_model}\n".encode())
    digest.update(index)
    documents = []
    for page in pages:
        document = (SNAPSHOT / "pages" / page["file"]).read_bytes()
        digest.update(document)
        documents.append(document)
    snapshot_hash = digest.hexdigest()
    with connection() as conn:
        if conn.execute("SELECT value FROM rag_meta WHERE key=%s", (META_KEY,)).fetchone() == (snapshot_hash,):
            count = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(TABLE)).fetchall()[0][0]
            logger.info("rag_ingest_unchanged", extra={"chunks": count})
            return count
    rows, skipped, repeated = _rows(pages, documents)
    vectors = _embeddings().embed_documents([row[3] for row in rows])
    with connection() as conn:
        conn.execute(sql.SQL("DELETE FROM {}").format(TABLE))
        conn.cursor().executemany(
            sql.SQL("""
            INSERT INTO {} (chunk_id,url,title,content,collected_at,config,embedding)
            VALUES (%s,%s,%s,%s,%s,%s,%s::vector)
            """).format(TABLE),
            ((*row, _vector(vector)) for row, vector in zip(rows, vectors, strict=True)),
        )
        conn.execute(
            "INSERT INTO rag_meta (key,value) VALUES (%s,%s) ON CONFLICT (key) DO UPDATE SET value=excluded.value",
            (META_KEY, snapshot_hash),
        )
    logger.info(
        "rag_ingested", extra={"pages": len(pages), "skipped": skipped, "repeated_lines": repeated, "chunks": len(rows)}
    )
    return len(rows)


def search(query: str, *, client: OpenAIDecisions | None = None) -> SearchResult:
    settings = get_settings()
    embeddings = _embeddings()
    start = perf_counter()
    result = embeddings.client.create(model=settings.embedding_model, input=query)
    usage = [ModelUsage(settings.embedding_model, result.usage.prompt_tokens, 0, int((perf_counter() - start) * 1000))]
    params = {"query": query, "vector": _vector(result.data[0].embedding), "limit": settings.rag_top_k}
    with connection() as conn:
        candidates = [Chunk(*row) for row in conn.execute(CANDIDATES.format(table=TABLE), params)]
    ranked = []
    if candidates:
        if client is None:
            client = OpenAIDecisions(model=FILTER_MODEL, timeout=settings.model_timeout_seconds, max_retries=1)
        questions: dict[str, Question] = {
            str(i): Predicate(instructions=RELEVANCE.format(passage=chunk.text)) for i, chunk in enumerate(candidates)
        }
        start = perf_counter()
        response = client.invoke({"input": query, "questions": questions})
        usage.append(
            ModelUsage(
                FILTER_MODEL,
                response.usage.input_tokens or 0,
                response.usage.output_tokens or 0,
                int((perf_counter() - start) * 1000),
            )
        )
        answers = response.predicates
        for i, chunk in enumerate(candidates):
            answer = answers.get(str(i))
            if answer and answer.probability >= settings.rag_min_relevance:
                ranked.append((answer.probability, chunk))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
    logger.info("rag_search", extra={"candidates": len(candidates), "kept": len(ranked)})
    return SearchResult([chunk for _, chunk in ranked], usage)
