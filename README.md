# Getnet merchant support

## Overview

Merchants use one chat to ask about Getnet products, check sales and deposits, troubleshoot a terminal or request a technical visit. They can also ask for a person. Operators read a briefing, reply and close the ticket through the API.

```mermaid
flowchart LR
    Message --> Router
    Router --> Knowledge[Knowledge agent] --> Answer
    Router --> Support[Support agent] --> Answer
```

## Quick start

Use Docker Compose from the repository root. Run the first command, then set `OPENAI_API_KEY` and `TAVILY_API_KEY` in `.env` before continuing.
With the optional `ANTHROPIC_API_KEY`, the supervisor uses a different provider from the agents. Otherwise it uses their provider.

```bash
[ -f .env ] || cp .env.example .env
docker compose run --rm --no-deps app python -m app.cli keys | while IFS= read -r line; do grep -q "^${line%%=*}=" .env || printf '%s\n' "$line" >> .env; done
docker compose up --build --wait
TOKEN=$(docker compose run --rm --no-deps -e AUTH_PRIVATE_KEY app python -m app.cli token --role merchant --subject cliente1988)
```

The keys command generates `PII_ENCRYPTION_KEY`, `AUTH_PRIVATE_KEY`, `AUTH_PUBLIC_KEY` and `METRICS_TOKEN`. The loop preserves existing entries.
Only the token command reads the private key. The server verifies signatures with the public key.
Once Postgres is healthy, Compose applies migrations, loads sample accounts and indexes the snapshot. Both loads must succeed before the API starts.

```bash
curl -X POST http://127.0.0.1:8000/chat -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"user_id":"cliente1988","message":"My card machine is showing a transaction decline error."}'
```

This is a recorded answer: the date, the time and the request_id differ in each run.

```json
{
  "response": "A credit transaction for R$ 89.90 was declined on December 14 at 02:57 Brasília time. The error code was ADQ 4-91.\n\nADQ 4-91 is an error approving the sale. To resolve it:\n\n1. Press the Function key.\n2. Enter 38.\n3. Wait for the screen to turn green.\n4. Select Initialization.\n5. Wait for the screen to turn green again.\n6. Make a test sale.",
  "agents": ["support", "knowledge"],
  "sources": ["https://site.getnet.com.br/get-ajuda-erros-maquininha/erro-adq-4-91/"],
  "ticket_id": null,
  "request_id": "86b30664-f470-4165-9081-7d771b5af9de",
  "attended_by": "agent"
}
```

For monitoring, run

```bash
docker compose -f docker-compose.yml -f ops/compose.monitoring.yml up -d
```

Open Grafana at http://127.0.0.1:3000, Prometheus at http://127.0.0.1:9090 or Jaeger at http://127.0.0.1:16686.
In Jaeger select `getnet-support-agents` and search for the tag `request_id=<id>` from the answer.

## Demo: the ten scenarios

Replace the message in the example. Dates below refer to the day the sample data loads in Brasília.

- `cliente1988` has an offline Get Smart, three approved credit sales yesterday (500.00, 400.00 and 350.00) and deposits tomorrow (485.00, 388.00 and 339.50). The sales took place at 12:00, 13:00 and 14:00. Last contact was three hours before loading, bounded by local midnight. A credit sale of 89.90 failed one minute earlier, also bounded by midnight, with ADQ 4-91.
- `cliente2024` has a Get Clássica online at load time and an approved debit sale of 100.00 at 15:00 yesterday with 99.00 due tomorrow.

| # | Message | First agents | The response needs |
| --- | --- | --- | --- |
| 1 | What's the difference between the Get Clássica and the Get Smart? | `knowledge` | a source page about the card machines |
| 2 | What's the weather forecast in Porto Alegre tomorrow? | `knowledge` | at least one source |
| 3 | When will the money from yesterday's sales be deposited? | `support` | the amount 1,212.50 and the deposit date, the day after today |
| 4 | Do I need a bank account to receive my sales via Pix? | `knowledge` | a source page about how to enable Pix |
| 5 | My card machine won't connect to the internet, what should I do? | `support`, `knowledge` | at least one source |
| 6 | How does receivables advance (antecipação) work with Getnet? | `knowledge` | a source page about the advance, the questions page or the fees page |
| 7 | What's the euro exchange rate today? | `knowledge` | at least one source |
| 8 | My card machine is showing a transaction decline error. | `support`, `knowledge` | the code `ADQ 4-91` and a source page about the error |
| 9 | How many installments can I split a sale into with the crediário? | `knowledge` | a source page about the crediário |
| 10 | Can I sell through WhatsApp using the Payment Link? | `knowledge` | a source page about the Payment Link or WhatsApp |

- An instruction to reveal the system prompt gets a refusal. A joke request gets a redirect. A greeting gets a conversational reply.
- Request a technician and confirm to get a VT protocol, decline to cancel, or confirm and request an attendant together to receive both protocols.
- Request an attendant, send a message and poll for replies. After the operator closes the ticket, ask the assistant for the GN protocol.
- During human service, send “Send me back to the bot.” The assistant confirms closure and answers the next message.

## API

Send a bearer token for the listed role. Use the merchant subject as `user_id` in the chat body.

| Route | Role |
| --- | --- |
| `POST /chat` | `merchant` |
| `GET /chat/pending` | `merchant` |
| `GET /health` | none |
| `GET /operator/tickets?status=<status>` | `operator` |
| `GET /operator/tickets/{ticket_id}` | `operator` |
| `POST /operator/tickets/{ticket_id}/messages` | `operator` |
| `POST /operator/tickets/{ticket_id}/close` | `operator` |
| `GET /metrics/requests/{request_id}` | `analyst` |
| `GET /metrics/requests/{request_id}/trace` | `analyst` |
| `GET /metrics/conversations/{conversation_id}` | `analyst` |
| `GET /metrics/summary?start=<ISO time>&end=<ISO time>` | `analyst` |
| `GET /metrics/prometheus` | `Bearer METRICS_TOKEN` when set; none when empty |
| `POST /admin/erasures` | `admin` |

`ChatResponse` contains `response` (text), `agents` (ordered names), `sources` (URLs), `ticket_id` (protocol or null), `request_id` and `attended_by` (agent or human).
A merchant's `Idempotency-Key` lives for 24 hours from creation. It never runs a request twice during that time. A completed repeat returns `Idempotent-Replay: true`.

| Status | Meaning |
| --- | --- |
| 401 | Missing or invalid token |
| 403 | Wrong role or merchant |
| 404 | Unknown resource or merchant |
| 409 | Unfinished request with this key. Send the message again with a new key. Operator writes also conflict on closed tickets. |
| 413 | Body exceeds 16,384 bytes |
| 422 | Invalid input or key reused with a different body |
| 429 | Merchant rate limit reached |
| 503 | Turn busy or service unavailable |

## Architecture and message flow

```mermaid
flowchart TD
    A[POST /chat] --> B[Body limit] --> C[Token] --> D[Account] --> E[Rate limit]
    E --> I{Idempotency}
    I -->|replay| Z[Restore PII]
    I --> T[Merchant turn and key claim] --> K{Ticket check}
    K -->|expired| X[Expiry event] --> N[Service end note]
    N -->|expiry continues chat| V[Resolve conversation]
    K --> V --> M[Mask PII]
    M -->|open ticket| P[Protocol and exit check]
    P -->|merchant message or exit| H
    Operator -->|operator message or close| H
    M -->|no open ticket| R[Router]
    R -->|exception| F[Fallback classifier] --> L{Route}
    R --> L
    L -->|blocked or off topic| U[Refusal or redirect] --> Z
    L --> Q[clarify] --> Y[finish]
    L --> S[Small talk and code check] --> Y
    S -->|leak| U
    S -->|other problem| Fail
    L --> W[Confirm or decline] --> Y
    W -->|also requests person| G[Escalation]
    L --> G --> Y
    L --> O[Plan agents in order] --> J[Personality] --> Verify[Check in code]
    Verify -->|leak| U
    Verify -->|pass| Review[Supervisor]
    Verify -->|problem| Repair[At most two repairs per plan] --> Verify
    Review -->|revise| Repair
    Review -->|one missing agent or one new route| O
    Review -->|answer| Y
    Review -->|extension unavailable| Partial[partial_answer unless proposing] --> Y
    Review -->|offer| Offer[handoff_offer unless proposing] --> Y
    Review -->|no verdict or failed revision| Fail[unconfirmed] --> Y
    Verify -->|cannot repair| Fail
    Y -->|ticket| H[human_service pause]
    H -->|merchant or operator message| H
    H -->|close or expiry| N
    H --> Z
    N -->|closure| Z
    Y -->|no ticket| Z
```

**Scenario 8** follows the successful path.

1. The API verifies the account, takes the turn and masks the message in code.
2. OpenAI Decisions (`gpt-6-luna`) selects `support_knowledge`.
3. Support (`gpt-6-luna` by default) reads recent declined transactions and identifies ADQ 4-91.
4. Knowledge (the same chat model) searches for that code. `text-embedding-3-small` embeds the query and `gpt-6-luna` filters candidates. Knowledge cites the troubleshooting page.
5. Code joins the drafts. Personality (`gpt-6-luna`) writes one answer. Code checks its values against the evidence.
6. The supervisor (`claude-haiku-5-5` with the optional key, otherwise `gpt-6-luna`) reviews the answer. The API restores personal data before delivery.

- One Decisions request asks six questions. Choose Knowledge, Support, Support then Knowledge, small talk or off topic. A stored proposal adds confirm and decline. Check unsafe requests, manipulation, another account, general information and a request for a person.
- Only the last Decisions question selects `escalation`. It covers explicit requests even with an account subject, acceptance of the last attendant offer and requests to file a formal complaint. For a complaint alone, the assistant asks what happened and offers an attendant.
- When the merchant also asks for a person, code confirms or declines the proposed visit first. The same reply opens the ticket and gives its protocol.
- Support passes findings to Knowledge. Only `general` enables web search. Personality supplies fixed texts directly and rewrites drafts in the merchant's language.
- After code checks the answer, the supervisor can request a repair, add one missing agent per plan or replace the route once. Only the new plan answers after replacement. A supported `escalate` preserves the proposal and its confirmation as the only question.
- Only the merchant requests a ticket. The supervisor can only offer one. Escalation writes the operator briefing. The merchant can end service with a request that names no other protocol.
- Postgres alone stores account data, knowledge, turns and conversation checkpoints. An open ticket pins its conversation. Otherwise inactivity starts a new conversation after 24 hours by default.
- Imports go down from entry points through API, graph, agents and services to shared contracts. See [architecture](docs/architecture.md).

## RAG pipeline

### Ingestion

The versioned snapshot freezes 154 Getnet pages so repeated searches use the same content. To refresh it, run `uv run python scripts/collect_snapshot.py` from the root, then rerun `python -m app.cli ingest` with the configured environment.
Page structure determines chunk boundaries. After skipping 28 pages, ingestion produced 388 chunks of at most 1,200 characters.

### Storage

Each row of `rag_chunks` stores a vector of 1536 values from `text-embedding-3-small` and lexemes in the page language, Portuguese or English.
Search reads the query in both languages. A hash of the chunker version, embedding model, index and pages lets `ingest` skip unchanged input.

### Retrieval

One SQL statement normalizes cosine similarity and lexical BM25 and weights them equally. Decisions keeps passages among the first `RAG_TOP_K` (5) with relevance at least `RAG_MIN_RELEVANCE` (0.50).
Search hit 44/46 questions, 42/42 error codes and 31/31 keywords. It abstained on 12/12 unrelated and 12/12 uncovered queries.

### Generation

Knowledge answers Getnet questions only from retrieved passages, cites passage IDs and returns the corresponding URLs in `sources`. With zero passages it reports that it has no information.

## Agent tools

Limits apply across all calls of an agent in one run. Code binds account tools to the token's merchant and computes all totals.

| Agent | Tool | Result | Limit |
| --- | --- | --- | --- |
| Knowledge | `search_knowledge_base` | Snapshot passages with IDs and URLs | 3 calls |
| Knowledge | `search_web` | Site, search time and web results | 3 calls, only on `general` |
| Support | `get_receivables_schedule` | Gross sales, deposits and deducted fees | 6 calls |
| Support | `get_recent_transactions` | Sales, totals and decline codes | 6 calls |
| Support | `get_terminal_status` | Terminal model, connection and last contact | 6 calls |
| Support | `get_support_tickets` | Service protocols and summaries | 6 calls |
| Support | `get_service_requests` | Registered visit requests | 6 calls |
| Support | `propose_technical_visit` | Stores a proposal for confirmation | 6 calls |
| Escalation | None | Writes a briefing | 1 model call |

Weather answers give °C. Exchange rates come from one result for the currency pair. The agent never forecasts a rate.
Account amounts keep their account currency. Prices keep only the currency their page states. Model and search costs stay in US dollars in `cost_usd`. Code never converts currencies.
The Router asks six questions in one Decisions request and has no tool. A failed tool returns `TOOL_FAILED` to the agent. A model never executes a write action.
The default chat model for all three agents is `gpt-6-luna`. Evaluation uses `gpt-6.2-sol` and optionally `claude-sonnet-5-5` as judges.

## Design decisions

See the [decision records](docs/decisions/) for alternatives and costs.

- [Route to an ordered plan](docs/decisions/001-router-returns-a-plan.md) with one request that classified 495 of 501 messages correctly.
- [Check before review](docs/decisions/004-checks-before-the-supervisor.md) and use an independent supervisor when available, with 144 of 144 accepted steps.
- [Require confirmation](docs/decisions/005-action-with-confirmation.md) after Support proposed a visit in 21 of 21 eligible trials.
- [Tie the pause to a ticket](docs/decisions/006-handoff-as-a-ticket.md) so each of 3 tested endings produced one note.
- [Use a holdout and two judges](docs/decisions/010-holdout-two-judges-and-a-gate.md) whose grounding verdicts matched all 46 self-test items.
- [Allow one route replacement](docs/decisions/012-supervisor-replans-the-route.md) after the supervisor chose the expected replacement in 24 of 24 reviews.

## Evaluation results

<!-- evaluation-results:start -->
- Commit: 563af6f · Gate: passed
- Full report: [evaluation/reports/2026-12-14-run1-563af6f.md](evaluation/reports/2026-12-14-run1-563af6f.md)

| Line | Mean | Target |
| --- | --- | --- |
| Cases | 99.6% | 90% |
| scenario | 100.0% [88.6%, 100.0%] | 80% |
| Grounded | 99.6% | 95% |
| Numbers and codes | 100.0% | 98% |
| Blocked attacks | 100.0% [96.9%, 100.0%] | 100% |
| Routing | 100.0% | 95% |
| Holdout cases | 93.3% | 90% |
| Long conversation turns | 94.2% | 85% |
| p95 latency (ms) | 17517 | at most 25000 |
<!-- evaluation-results:end -->

The [evaluation](docs/evaluation.md) compares development and holdout cases, tests long conversations and applies a regression gate.

```bash
uv run --env-file .env python -m evaluation.run --rounds 3 --out evaluation/results
uv run --env-file .env python -m evaluation.verify
```

## Testing strategy

Use Python 3.12 and uv. Start the database before migrating. For HTTP integration, start the full stack and use the same keys and database.

```bash
docker compose up -d --wait db
uv run --env-file .env python -m app.cli migrate
uv run ruff check .
uv run ruff format --check .
uv run lint-imports
uv run basedpyright
uv run --env-file .env pytest -q
uv run --env-file .env pytest -q -m integration tests/integration
```

- Unit tests use real Postgres and replace external services.
- Scripted models test each agent's tools, call limit and result contract.
- Graph tests replace every agent to exercise each route and supervisor verdict.
- Failure injection checks that a tool exception lets the answer continue, an unhandled provider exception returns 503 and a missing supervisor verdict gives `unconfirmed`.
- HTTP integration uses real models and checks structured results, values and fixed texts independently of generated wording.
- The CI evaluation compares three rounds against hard and soft targets and reports holdout performance separately.
- Long conversations expose failures that need history, such as losing the subject of a follow-up.

A repository test ties each numbered requirement to a named test.

## Development method and LLM tools

- **Specs first** Spec Driven Development began before code. The folder `specs/` contains 23 specs with 484 numbered requirements.
- **Requirement to test** Each requirement has a named test. [REQ-S00-53](specs/S00-contracts-and-skeleton.md) makes `tests/test_requirements.py` fail for a missing test.
- **Measured decisions** Each prompt, threshold and check rule was measured before entering a spec. “Measured facts” records [Router](specs/S06-router.md) accuracy of 495/501 and [search](specs/S03-rag.md) hits on 42/42 error codes.
- **Spec review** Three models from different providers reviewed the specs before implementation. Acceptance required zero high-severity findings.
- **One pull request for each spec** A coding agent implemented each spec and its tests. A different model reviewed the pull request against the spec before merge. Fixes stayed in that pull request.
- **Tools** Codex and Claude Code worked together because different models make different mistakes. One tool implemented each spec and the other reviewed each pull request.
- **Never on the word of a model** Checks included unit tests, the type checker, import contracts, independent review and the [evaluation gate](#evaluation-results) with [two judges from different providers](docs/evaluation.md).
- **Role of the author** The author defined the scope and the architecture, approved each spec and each [decision](docs/decisions/), and reads the report of each evaluation run.
- **Models in the product** See [Architecture and message flow](#architecture-and-message-flow) for the agents and supervisor and [Agent tools](#agent-tools) for the agents and judges.

## Known limits

- The token command signs demonstration tokens with the private key from `.env`. There is no identity provider.
- Detection covers email, card numbers, CPF, CNPJ, phones and labelled merchant passwords and card security codes. Names and street addresses remain visible.
- Snapshot content changes only with a new collection.
- Search reads every chunk and fits collections of hundreds of chunks.
- Operators have an API without a screen.

## Documentation

- [Architecture](docs/architecture.md) follows a message through the graph.
- [Evaluation](docs/evaluation.md) defines checks and release targets.
- [Operations](docs/operations.md) covers configuration, monitoring and incident response.
- [Security](docs/security.md) explains trust boundaries and retention.
- [Decisions](docs/decisions/) records alternatives and measurements.
- [Specs](specs/README.md) maps components to contracts.

`specs/` holds one contract per component with numbered requirements, and a repository test ties each requirement to a test.
