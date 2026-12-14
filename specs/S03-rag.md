# S03 — Knowledge base search

## Purpose

The Knowledge agent searches the Getnet pages of the snapshot and gets only passages that answer its query, most relevant first, each with its URL, title and collection date. Chunks follow the structure of each page, so a passage carries its heading path. `ingest` builds the index once for a snapshot and does nothing while the snapshot and the chunk rules stay the same.

## Owned files

- `app/rag/`
- `tests/rag/`

## Requirements

### Page text

- **REQ-S03-01** Before splitting, apply the table rules of the Interface and render each data table row as one line of column labels and values. Expand group headings across their columns and join them with subheadings. Keep layout tables without a header unchanged. Keep each rate and price with its label, and each product with its features on the same line. Preserve each monetary value in its original currency. A row may carry a currency only if the page declares it for that cell, column or table in a cell, header or caption. Leave an unmarked value without a currency when the page declares none. Never infer a currency from another column, the language or the country. Never convert amounts. The page text is a list of lines. Each text node of the parsed HTML belongs to its nearest ancestor whose tag is in `BLOCK_TAGS`. Comments, text inside `script`, `style` or `noscript`, text of white space only, and text without such an ancestor are dropped. Consecutive text nodes of one block form one line: the nodes joined by a space, with each run of white space reduced to one space.
- **REQ-S03-02** A line has a level. When its block is a heading `h1` to `h6`, or is inside one, the level is the heading number. Otherwise, when the line is a short title, the level is 7. Otherwise the level is 0, a body line. A short title has at most 80 characters, does not end with `:`, `.`, `;` or `,`, and either the classes of its block hold one of `TITLE_CLASS_WORDS` (lower case) or every text node of the line is inside `strong` or `b`.
- **REQ-S03-03** The size of a list of lines is the sum of `len(text) + 1` over its lines. A page whose lines have a size below 200 is skipped. The other pages are the kept pages.
- **REQ-S03-04** A line text is repeated when at least one fifth of the kept pages hold it (`pages * 5 >= kept pages`), counted once for each page. Repeated lines are removed from every kept page, at every level. After the removal, a page whose body lines have a size below 200 is skipped.

### Chunks

- **REQ-S03-05** The heading path of a page starts empty. A line of level `L > 0` closes the current chunk, removes the path entries of level `L` and above, and becomes the entry of level `L`. The prefix is the page title and the path texts, in level order, without repeated texts, joined by ` > `, and cut to its first `PREFIX_CHARS` characters.
- **REQ-S03-06** The piece limit is `CHUNK_CHARS - len(prefix) - 1`. A body line longer than the piece limit is cut into pieces: each cut is at the last space before character `limit`, or at `limit` when there is no space, and the rest loses its leading spaces. Before a piece is added, when the chunk has body lines and `len(prefix) + 1 + size(body lines) + len(piece) > CHUNK_CHARS`, the chunk closes. A closed chunk with body lines is `prefix + "\n" + "\n".join(body lines)`. No chunk has more than `CHUNK_CHARS` characters.
- **REQ-S03-07** After the page is read, each chunk joins the chunk before it when `len(before) + len(chunk) + 1 <= CHUNK_CHARS`. The joined text is `before + "\n" + chunk`, with a leading `<title> > ` or `<title>\n` of the chunk removed.
- **REQ-S03-08** The id of a chunk is `uuid5(NAMESPACE_URL, "<url>#<index>")`, with the index of the chunk in its page. A row holds `chunk_id`, `url`, `title`, `content` (the chunk text), `collected_at` (of the page in `snapshot/index.json`), `config` and `embedding`. `config` is the text search configuration of the language of the page: `english` when the first segment of the URL path is `en`, as in `https://www.getnet.net/en/...`, and `portuguese` for every other page. The database builds the `lexemes` of the row with this configuration.

### Ingestion

- **REQ-S03-09** `ingest` reads `snapshot/index.json` and each page at `snapshot/pages/<file>`, where `<file>` is the `file` of the page in `index.json`. The folder is `Path(__file__).resolve().parents[2] / "snapshot"`, never the working directory and never the network.
- **REQ-S03-10** The snapshot hash is the SHA-256 hexadecimal digest of, in order: `CHUNKER_VERSION`, a line break, `get_settings().embedding_model`, a line break, the bytes of `snapshot/index.json`, and the bytes of each `snapshot/pages/<file>` in the order of `index.json`. When `rag_meta` holds this value under `META_KEY`, `ingest` makes no embeddings call, changes no row, logs `rag_ingest_unchanged` with `chunks`, and returns the number of rows of the chunks table.
- **REQ-S03-11** Otherwise `ingest` embeds the chunk texts with `embed_documents`, and in one transaction deletes every chunk row, inserts the new rows and stores the hash under `META_KEY`. It logs `rag_ingested` with `pages`, `skipped`, `repeated_lines` and `chunks`, and returns the number of chunks. A page that left the snapshot leaves no row.

### Search

- **REQ-S03-12** `search` embeds the query with `OpenAIEmbeddings(...).client.create(model=<embedding model>, input=query)`, then runs the candidate statement of the Interface with `rag_top_k` as the limit. The statement gives each chunk `0.5 * dense + 0.5 * lexical`, each score scaled to 0 to 1 over all chunks; dense is the cosine similarity and lexical is BM25 with `k1 = 1.2` and `b = 0.75`. The statement reads the query once with each of the two configurations, `portuguese` and `english`, and a term of one configuration scores only the chunks with that configuration.
- **REQ-S03-13** When there is at least one candidate, `search` sends one Decisions request: `input` is the query, and `questions` has one `Predicate` for each candidate, with the keys `"0"`, `"1"` and so on in candidate order, and the instructions `RELEVANCE.format(passage=<chunk text>)`. When there is no candidate, it sends no request.
- **REQ-S03-14** A candidate is kept when its predicate has an answer with `probability >= rag_min_relevance`. A candidate without an answer is dropped.
- **REQ-S03-15** The kept chunks are ordered by probability, highest first. Equal probabilities keep the candidate order.
- **REQ-S03-16** `search` returns `SearchResult(chunks, usage)`. `usage` has the embeddings call (`embedding_model`, `usage.prompt_tokens`, 0, duration in ms) and, when the filter ran, the filter call (`FILTER_MODEL`, `input_tokens or 0`, `output_tokens or 0`, duration in ms).
- **REQ-S03-17** `search` logs `rag_search` with `candidates` and `kept`, and never the query. It does not catch an error of the embeddings call, of the database or of the filter.
- **REQ-S03-18** Without `client`, `search` creates `OpenAIDecisions(model=FILTER_MODEL, timeout=model_timeout_seconds, max_retries=1)`. The embeddings object has `timeout=model_timeout_seconds` and `max_retries=1`. Parallel first calls of `search` in one process all work.

## Interface

### Table rules for REQ-S03-01

Parse with BeautifulSoup and `html.parser` before collecting text nodes. For each `table`, take its `tr` elements in document order.
Leave the table unchanged if there are no rows or the first row contains no `th`.
Otherwise take all `th` and `td` texts from the first row with `get_text(" ", strip=True)`.
Repeat each label by its integer `colspan`, defaulting to one. Remove the first row after processing the other rows.

For each later row take all `th` and `td` texts the same way, without expanding spans.
If the number of cells differs from the label count, leave the row unchanged.
If the row contains a `th` or an element of class `o-table-tax-calc__subheader`, append each text to its label with one space.
Strip both ends of each combined label and remove the subheader row.
Replace each remaining matching row with a `p` containing one `label: value` per column in order, joined by `" | "`.
Strip trailing colons from each label before adding `": "`.

Next select `.table-item-ca, .pricing-table-ca p, .product-card .product-info`.
Replace each selected element's contents with the texts of its direct child elements in order, except `br`.
Use `get_text(" ", strip=True)` for each child and join with `" | "`. Apply the normal block and whitespace rules afterward.

### Signatures and constants

```python
def search(query: str, *, client: OpenAIDecisions | None = None) -> SearchResult: ...
def ingest() -> int: ...
```

Constants of `app/rag/index.py`, not exported:

```python
CHUNK_CHARS = 1200
PREFIX_CHARS = 400
CHUNKER_VERSION = "structure-3"
META_KEY = "rag_snapshot_hash"
FILTER_MODEL = "gpt-6-luna"
BLOCK_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "td", "th", "dt", "dd", "summary", "blockquote", "figcaption", "button", "label", "div", "section", "article")
TITLE_CLASS_WORDS = ("bold", "title", "titulo", "heading")
```

- A change of a chunk rule or of a row value changes `CHUNKER_VERSION`. The module looks up the chunks table name (a `psycopg.sql.Identifier`), `META_KEY` and the snapshot path in module names, so a test can replace them.
- `snapshot/index.json` is a list of `{"file", "url", "title", "collected_at"}`; `collected_at` is `YYYY-MM-DD`. Tables `rag_chunks` and `rag_meta` of S00. Send a vector as the text `[v1,v2,...]` with `::vector`, each value written with `str(float(value))`.
- `OpenAIEmbeddings` from `langchain_openai`; `OpenAIDecisions` and `Predicate` from `langchain_openai.decisions`. No vector store class and no splitter library.

`app/rag/prompts.py`:

```python
RELEVANCE = """The input is a search query from a Getnet merchant. True when the passage below contains information that answers the query or a part of it. False when the passage is only about a similar subject.

Passage:
{passage}"""
```

Candidate statement, with `{table}` formatted as the identifier:

```sql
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
```

## Tests

Unit tests in `tests/rag/`, without network, against the Postgres of `docker compose`. A test that reads or writes chunks creates `CREATE TABLE "<unique name>" (LIKE rag_chunks INCLUDING ALL)`, replaces the table name, `META_KEY` (with a unique key) and the snapshot path, a temporary folder with `index.json` and `pages/`, with `monkeypatch.setattr`, and drops the table and deletes the key at the end. It replaces the function that creates the embeddings object with an explicit fake and passes a fake `client` to `search`.

- `test_req_s03_01_group_headers_and_visual_rows_stay_with_values`: expand a group over two columns, merge the next header row and remove both headers. Check all three visual selectors, including a line break, nested text and the exact separators. Keep a layout table without headings unchanged.
- `test_req_s03_01_tax_subheader_and_mismatched_rows`: merge a `td` subheader identified by class, strip label colons, preserve a short row and ignore an empty table.
- `test_req_s03_01_prices_keep_the_declared_currency_only`: a row with an amount in USD, another in EUR and a price without a currency keeps both marks and the unmarked price. A separate price without a mark stays unmarked.
- `test_req_s03_01_blocks_become_lines`: `<div><p>Pay <b>with</b>\n  Pix</p><!-- note --><script>x()</script></div><span>loose</span>` gives the one line `(0, "Pay with Pix")`.
- `test_req_s03_02_line_levels`: `h2` gives 2, a `span` inside `h3` gives 3, `<p><strong>Taxas</strong></p>` gives 7, `<p class="Titulo">Prazos</p>` gives 7; counter-proofs: `<p><strong>Atenção:</strong></p>` and a bold text of 81 characters give 0.
- `test_req_s03_03_short_page_is_skipped`: lines of size 199 are skipped, 200 are kept.
- `test_req_s03_04_repeated_lines_are_removed`: ten pages; a line in two pages is removed from both, a line in one page stays, a line three times in one page and in no other stays; a page left with body size 199 is skipped.
- `test_req_s03_05_heading_path_prefix`: title `T` and body lines of 700 characters; the lines `h2 A`, body, `h3 B`, body, `h2 C`, body, `h2 T`, body give the prefixes `T > A`, `T > A > B`, `T > C` and `T`.
- `test_req_s03_06_long_line_is_cut_at_a_space`: with the title `T`, a body line of 3,000 characters gives pieces that end before a space and join back to the line with single spaces, and no chunk passes 1,200 characters; a word of 1,300 characters gives a first chunk of exactly 1,200 characters; the body lines `"a" * 598` and `"b" * 600` give two chunks, because one chunk would have 1,201 characters. Counter-proof: `"a" * 597` and `"b" * 600` give one chunk of 1,200 characters. A heading of 500 characters gives a prefix of 400 characters, and no chunk passes 1,200 characters.
- `test_req_s03_07_small_chunks_are_joined`: title `T`, `h2 A`, body `zzz`, `h2 B`, body `www` give the one chunk `T > A\nzzz\nB\nwww`; two sections of 700 characters give two chunks.
- `test_req_s03_08_chunk_ids_and_rows`: the id is the same for the same URL and index and differs for another index; each row has the `collected_at` of its page. `test_req_s03_08_row_language_follows_the_url`: the pages `https://www.getnet.net/en/our-solutions` and `https://www.getnet.net/en` give rows with the configuration `english`. Counter-proof: `https://site.getnet.com.br/ensino/en/` and the other pages give `portuguese`.
- `test_req_s03_09_snapshot_path_ignores_working_directory`: after `monkeypatch.chdir(tmp_path)`, the module path still ends with `snapshot`; with a temporary snapshot, `ingest` reads `pages/001.html` for the entry `"file": "001.html"`, and a missing page file raises `FileNotFoundError`.
- `test_req_s03_10_unchanged_snapshot_skips_ingest`: a second `ingest` makes no embeddings call, returns the same count and leaves the rows. Counter-proofs: one changed page byte, another `CHUNKER_VERSION` and another `EMBEDDING_MODEL` each make a new ingest.
- `test_req_s03_11_ingest_replaces_rows_and_stores_hash`: the first `ingest` returns the chunk count and stores the hash; after one page changes and another leaves the index, the rows hold the new text and no row of the removed page; when the insert raises (a fake vector of 3 values), the rows and the hash stay as before.
- `test_req_s03_12_candidates_join_dense_and_lexical`: the query `erro 1-06` puts a chunk with `Erro ADQ 1-06` before a chunk with `Erro ADQ 1-07` and a nearer vector; counter-proof: a query without a shared word gives the order of the vectors; with `rag_top_k` 3 and four chunks, three candidates. `test_req_s03_12_lexical_score_uses_the_language_of_the_chunk`: three chunks with the same vector, and `rag_top_k` 1; the query `booking for a traveller` returns the chunk `The bookings of travellers` with the configuration `english`, and `reserva do viajante` returns the chunk `Reservas dos viajantes` with `portuguese`. Counter-proof: the same English text with the configuration `portuguese` does not win, and after every row gets `portuguese` the English query returns the first chunk by id.
- `test_req_s03_13_filter_request`: the request has the query as `input` and the keys `"0"`, `"1"`, `"2"`; the first instructions hold the first candidate text. An empty table sends no request, and `usage` has only the embeddings call.
- `test_req_s03_14_threshold_and_missing_answers`: probabilities 0.5, 0.49 and 0.9 for three of four candidates keep the first and the third.
- `test_req_s03_15_kept_chunks_by_probability`: probabilities 0.6, 0.9 and 0.6 give the order second, first, third.
- `test_req_s03_16_result_and_usage`: `Chunk` fields, `collected_at` as a `date`, and the two usage entries with the fake token counts.
- `test_req_s03_17_errors_propagate_and_log_has_no_query`: a fake client that raises makes `search` raise; `rag_search` has the two counts and no query text.
- `test_req_s03_18_parallel_first_searches`: 16 calls in 8 threads return the same result.

Integration tests, marker `integration`, with the default settings and the real snapshot:

- `test_req_s03_11_real_snapshot_gives_388_chunks`: `ingest` returns `388`, and a second `ingest` logs `rag_ingest_unchanged`.
- `test_req_s03_14_retrieval_set`: for each row of `evaluation/retrieval.jsonl`, `search(query)`. A row without `kind` (a question), or with `error_code` or `keyword`, hits when a kept URL contains one of its `expected` fragments. At least 43 of 46 questions, 41 of 42 error codes and 30 of 31 keywords hit, and at least 11 of 12 unrelated and 11 of 12 uncovered queries keep no chunk. Every result has at most five chunks.

## Acceptance

```bash
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run --env-file .env pytest -q tests/rag tests/test_repository_rules.py tests/test_requirements.py
uv run --env-file .env python -m app.cli ingest
uv run --env-file .env pytest -q -m integration tests/rag
```

`ingest` prints `388` for the snapshot of the repository.

## Out of scope

- An approximate index such as HNSW, and an inverted index: the statement reads every chunk, and 388 chunks need neither.
- A reranking model and a rule for a query without meaning.
- The LangChain tool around `search`: S04 owns it.

## Measured facts

- With these rules and the snapshot: 154 pages, 4 skipped before the removal, 10 repeated lines, 24 more skipped after it (28 in all), 388 chunks of 136 to 1,191 characters, median 920.5. The longest body line has 988 characters and the longest prefix of a chunk 288. The maximum of `len(prefix) + 1 + len(body line)` is 1,135. No line or prefix is cut.
- Retrieval with these chunks and `evaluation/retrieval.jsonl`, questions 44 of 46 (29 of the 30 about pages in Portuguese and 15 of the 16 about pages in English), error codes 42 of 42, keywords 31 of 31, unrelated abstention 12 of 12, uncovered abstention 12 of 12. One of the questions that miss asks for the deadline of chargeback documents.
- The score join of the statement found the page of an error code among five candidates for 80 of 80 code queries; similarity alone put it in the 3 nearest for 48 of 80. Postgres splits `1-06` into the lexemes `1` and `-06`.
- The relevance filter at 0.5 dropped 8 of 8 uncovered queries; at 0.7 one to three keyword queries lost their page, and at 0.3 one uncovered query kept a passage. 7 of 590 predicates came without an answer.
- `text-embedding-3-small` vectors have 1536 values. `client.create(...)` returns `usage.prompt_tokens`; `embed_query` returns no token count.
- `OpenAIEmbeddings.embed_documents` downloads the `tiktoken` table from `openaipublic.blob.core.windows.net` on first use.
- BeautifulSoup 4.15.0: `find_parent` accepts a tuple of tag names, and `soup.find_all(string=True)` returns `Comment` nodes, which are a subclass of `NavigableString`.
- The vector store `PGVector` of `langchain-postgres` 0.0.19 failed once in two parallel first searches with `Table 'langchain_pg_collection' is already defined`.
