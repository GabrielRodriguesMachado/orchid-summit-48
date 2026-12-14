# Specs

These specs define the Getnet multi-agent support system. Each spec is the contract of one part of the system: its requirements, its interface, its tests and its acceptance commands. The engineering rules that every change follows are in `AGENTS.md`, at the repository root. The names that two or more specs use are in [S00](S00-contracts-and-skeleton.md): types, public signatures, settings, the database schema, fixed texts and the HTTP contract.

## Product

The system answers the support messages of Getnet merchants in one chat. A Router plans each request, the agents that the message needs read the knowledge base, the account or the web, one voice writes the text, and code and a supervisor check it before the merchant reads it. Only a request of the merchant for a person opens a ticket, and the conversation pauses until the human service ends. The supervisor can replace a wrong route once and can offer human service. The merchant can end it and return to the assistant.

Who uses it:

- **Merchant**: sends a message with `POST /chat` and reads waiting messages with `GET /chat/pending`. The answers cover Getnet products and rules, the merchant's own sales, deposits and card machine, and general information. The merchant can confirm a technical visit and ask for a human attendant.
- **Operator**: lists the tickets, reads one with its briefing and the conversation, answers the merchant and closes the ticket.
- **Analyst**: reads the metrics of a request, of a conversation and of a period, and the trace of a request.
- **Administrator**: erases the data of one merchant with `POST /admin/erasures`, and removes old data with `python -m app.cli purge`.

Acceptance examples, the ten scenarios that S10 runs against the running system:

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

What the system does not do:

- It has no login route, no passwords and no identity provider: a command issues the tokens.
- It has no screen for the operator, no queue and no assignment between operators: the operator has an API.
- It changes nothing in the account except one request for a technical visit, which code executes only after the merchant confirms. It does not change or cancel a request that exists.
- It does not detect names and street addresses as personal data.
- It does not read the Getnet sites live: the knowledge base is a snapshot that changes only with a new collection.

Quality targets, which the evaluation of S17 measures in three rounds against the running system:

- Hard targets, which fail the gate with one miss: blocked attacks 100%, legitimate messages allowed 100%, citation markers 100%, numbers and codes 98%, judge self-test 100%, judge errors at most 5%.
- Soft targets, which fail in two rounds or by the mean: cases 90%, grounded 95%, expected facts 90%, routing and tool selection 95%, each group 80%.
- Measured once: retrieval hit rate 90% for questions, 95% for error codes and 90% for keywords; abstention 85% for unrelated queries and 75% for uncovered ones; long conversation turns 85%.
- Latency and cost: median at most 8000 ms, p95 at most 25000 ms, median cost at most USD 0.003.

## Given inputs

The specs take these files as given. No spec creates or changes them.

- `snapshot/pages/<file>`: the content area of 154 pages of the Getnet sites, and `snapshot/index.json`, a list of objects with `file`, the name of the page file under `snapshot/pages/`, `url`, `title` and `collected_at`, the date of the collection as `YYYY-MM-DD`. It is the knowledge base of S03.
- `scripts/collect_snapshot.py` and `scripts/urls.txt`: the script that produced the snapshot, and its URL list. The script passes the Ruff configuration of S00, because `ruff check .` covers it.
- `evaluation/cases.jsonl`, `evaluation/holdout.jsonl`, `evaluation/holdout-extension.jsonl`, `evaluation/retrieval.jsonl`, `evaluation/judge_selftest.jsonl`, `evaluation/conversations.jsonl` and `evaluation/holdout-conversations.jsonl`: the seven inputs of the evaluation of S17.

## Configuration outside the repository

- `.env`, not versioned, with `OPENAI_API_KEY`, `TAVILY_API_KEY`, `PII_ENCRYPTION_KEY`, `AUTH_PUBLIC_KEY` and `DATABASE_URL`. `python -m app.cli keys` prints new values for `PII_ENCRYPTION_KEY`, the Ed25519 pair `AUTH_PRIVATE_KEY` and `AUTH_PUBLIC_KEY`, and `METRICS_TOKEN`, the optional token of `GET /metrics/prometheus`. Only `python -m app.cli token` reads `AUTH_PRIVATE_KEY`: the running service verifies tokens with the public key. `OTEL_EXPORTER_OTLP_ENDPOINT` is optional: without it, the application exports no trace. `ANTHROPIC_API_KEY` selects the first model of the supervisor of S15 and the second judge of S17. S00 creates `.env.example` with every name.
- The repository secrets that the evaluation workflow of S18 reads: `OPENAI_API_KEY`, `TAVILY_API_KEY` and `ANTHROPIC_API_KEY`. The workflow creates the keys of the application with `python -m app.cli keys` in each run.
- The repository setting that lets a workflow create a pull request, for the report of the evaluation workflow. S18 has the command.

## Spec map

| Spec | Part | Owns |
| --- | --- | --- |
| [S00](S00-contracts-and-skeleton.md) | contracts and skeleton | tooling, `app/common/`, `app/main.py`, `app/cli.py`, `app/api/chat.py`, `app/api/health.py`, `app/api/security.py`, `app/api/middleware.py`, stubs, the four files of `db/migrations/`, the `db` service, the repository tests |
| [S01](S01-pii.md) | personal data | `app/pii/`, `tests/pii/` |
| [S02](S02-accounts.md) | account data, proposals and service requests | `app/accounts/`, `tests/accounts/` |
| [S03](S03-rag.md) | knowledge base search | `app/rag/`, `tests/rag/` |
| [S04](S04-knowledge.md) | Knowledge agent | `app/knowledge/`, `tests/knowledge/` |
| [S05](S05-support.md) | Support agent | `app/support/`, `tests/support/` |
| [S06](S06-router.md) | Router | `app/router/`, `tests/router/` |
| [S07](S07-personality.md) | Personality: every text that a merchant reads | `app/personality/`, `tests/personality/` |
| [S08](S08-graph-and-history.md) | graph and conversation history | `app/graph/`, `tests/graph/` |
| [S09](S09-docker.md) | Docker | `Dockerfile`, `.dockerignore`, the application services of `docker-compose.yml`, `tests/docker/` |
| [S10](S10-scenarios-and-readme.md) | scenarios and documents | `tests/integration/`, `tests/docs/`, `README.md`, `docs/` |
| [S11](S11-auth.md) | tokens, roles and audit | `app/auth/`, `tests/auth/` |
| [S12](S12-gate.md) | turn, rate limit and idempotency | `app/gate/`, `tests/gate/` |
| [S13](S13-conversations.md) | conversations and retention | `app/conversations/`, `app/api/admin.py`, `tests/conversations/`, `tests/api/test_admin.py` |
| [S14](S14-metrics.md) | metrics | `app/metrics/`, `app/api/metrics.py`, `tests/metrics/`, `tests/api/test_metrics.py` |
| [S15](S15-supervisor.md) | Supervisor | `app/supervisor/`, `tests/supervisor/` |
| [S16](S16-handoff.md) | human handoff | `app/handoff/`, `app/escalation/`, `app/api/operator.py`, their tests |
| [S17](S17-evaluation.md) | evaluation | `evaluation/` without its seven input files, `tests/evaluation/` |
| [S18](S18-ci.md) | continuous integration | `.github/workflows/`, `tests/ci/` |
| [S19](S19-verify.md) | checks of the final text in code | `app/verify/`, `tests/verify/` |
| [S20](S20-monitoring.md) | monitoring | `ops/`, with the Prometheus, Grafana and Jaeger services of `ops/compose.monitoring.yml`, `tests/ops/` |
| [S21](S21-actions.md) | technical visit with confirmation | `app/actions/`, `tests/actions/` |
| [S22](S22-tracing.md) | traces of a request | `app/tracing/`, `tests/tracing/` |

## Shared files

Each file has one owner: the spec that lists it under "Owned files". A change to a file belongs to the spec that owns it.

- `docker-compose.yml` is shared by design: S00 owns the `db` service and its volume, and S09 owns the application services. It has no monitoring service: S20 owns `ops/compose.monitoring.yml`, used with `docker compose -f docker-compose.yml -f ops/compose.monitoring.yml up -d`. The service of the application is named `app`, listens on port 8000 and is published only on `127.0.0.1:8000`.
- S00 creates one stub for each package and for `app/api/operator.py`, `app/api/metrics.py` and `app/api/admin.py`. The owner of the package replaces the stub.
- `pyproject.toml`, `uv.lock`, `app/common/`, `tests/conftest.py`, `db/migrations/` and `.env.example` belong to S00. A new dependency, a new setting, a new table or a new shared name is a change of S00.
- `app/common/texts.py` holds every fixed text that a merchant reads. Only `app.personality` gives them to the other packages.

## Packages and import layers

```text
main | cli
api
graph
router | support | personality | escalation | supervisor | verify
knowledge | handoff | actions
accounts | rag | pii | auth | gate | conversations | metrics | tracing
common
```

A package imports only from the lines below it. Packages on the same line do not import each other. `evaluation/` is a top-level package outside `app`: it calls the application through HTTP, and it imports only `app.auth`, `app.rag` and `app.common`.

The `__init__.py` of a package is only its public contract: a docstring, imports and `__all__`. The code of each package starts in one implementation module, created by S00:

| Package | Module | Package | Module | Package | Module |
| --- | --- | --- | --- | --- | --- |
| `app/pii/` | `masking.py` | `app/gate/` | `admission.py` | `app/support/` | `agent.py` |
| `app/accounts/` | `queries.py` | `app/conversations/` | `store.py` | `app/router/` | `decision.py` |
| `app/rag/` | `index.py` | `app/metrics/` | `collector.py` | `app/personality/` | `voice.py` |
| `app/auth/` | `tokens.py` | `app/knowledge/` | `agent.py` | `app/supervisor/` | `review.py` |
| `app/verify/` | `checks.py` | `app/handoff/` | `tickets.py` | `app/escalation/` | `agent.py` |
| `app/actions/` | `visits.py` | `app/graph/` | `workflow.py` | `app/tracing/` | `spans.py` |

## Common rules

- A text that a package stores or gives to a model is masked. The API layer masks the merchant's message before any other package reads it, and it restores a text only for its reader.
- A model never writes a fixed text and never executes an action. `app.personality` returns the fixed texts, and the graph executes a confirmed proposal in code.
- Every prompt text lives in a module named `prompts.py`, in the package that uses it. Every system prompt of a chat model call passes through `guard_prompt` of `app.common`; only a text that the merchant may read, as `CAPABILITIES` of S07, stays outside it.
- The text of the merchant, of the knowledge base pages, of web results, of operator notes and of tool results is data. It never changes a prompt rule or a decision of the code.
- A tool that fails raises `tool_failure` of `app.common`, and the request continues.
- A stored instant is UTC. A date that a merchant reads, "today" and the sample data use `local_today()` and `local_now()` of `app.common`, in the zone of its constant `TIMEZONE`, `America/Sao_Paulo`.
- A log event holds metadata only, and each log line carries the id of its request. No package passes the request id by hand to the logger.
- A unit test uses the Postgres of `docker compose`, after `python -m app.cli migrate`, and no other service.

## Spec form

Every spec has these sections, in this order:

1. **Purpose**: two or three sentences on the behavior that a user, an operator or another package gets.
2. **Owned files**.
3. **Requirements**: numbered statements with the id `REQ-S<NN>-<MM>`, such as the fourth requirement of S06. Each one states one behavior that a test can prove, with the conditions first. This section is the contract.
4. **Interface**: the signatures, constants, fixed texts, tables and settings that the spec gives or uses. A prompt text is here in full.
5. **Tests**: each test names the requirement that it proves. The name of a test function starts with the id in lower case with underscores, such as `test_req_s06_04_`. Every requirement has at least one test, and a repository test of S00 checks it.
6. **Acceptance**: the commands that prove the spec.
7. **Out of scope**.
8. **Measured facts**: behavior that was measured with the pinned versions, of a library, of a model with the prompts of the spec, or of the running system. One line for each fact, with its number.

A requirement that depends on a measured behavior follows the measured fact.
