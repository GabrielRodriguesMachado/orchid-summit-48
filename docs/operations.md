# Operations

## Start and stop

Follow [Quick start](../README.md#quick-start) to configure the keys. Run `docker compose up --build --wait`.
Check `GET /health` for database readiness. Use `docker compose logs app` to inspect request IDs and errors.
For monitoring use the same project and both files.

```bash
docker compose -f docker-compose.yml -f ops/compose.monitoring.yml up -d
```

Stop with `docker compose -f docker-compose.yml -f ops/compose.monitoring.yml down` or `docker compose down` for the base stack. Keep the data volume for the next start.

## Settings

Configure `.env` before starting the application. Compose overrides the database address for containers and clears the signing key in services.

| Variable | Default | Field and rule |
| --- | --- | --- |
| `OPENAI_API_KEY`, `TAVILY_API_KEY` | required at the server start | read by the OpenAI SDK and by the web search of S04 |
| `ANTHROPIC_API_KEY` | unset | read by the Anthropic SDK, for the supervisor of S15 and the second judge of S17 |
| `PII_ENCRYPTION_KEY` | required | `pii_encryption_key`, a Fernet key |
| `AUTH_PUBLIC_KEY` | required | `auth_public_key`: an Ed25519 public key, 32 raw bytes as unpadded URL-safe base64 (43 characters) |
| `AUTH_PRIVATE_KEY` | not a setting | read only by `python -m app.cli token`, from the environment; no field of `Settings` |
| `DATABASE_URL` | required; `localhost:5433/getnet` in `.env.example` | `database_url` |
| `DATABASE_POOL_SIZE` | `40` | `database_pool_size`: the largest size of each pool, one connection for each server thread |
| `AUTH_ISSUER` | `getnet-support-agents` | `auth_issuer`, the claim `iss` |
| `AUTH_AUDIENCE` | `getnet-support-api` | `auth_audience`, the claim `aud` |
| `AUTH_TOKEN_MINUTES` | `60` | `auth_token_minutes` |
| `CHAT_MODEL` | `gpt-6-luna` | `chat_model` |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | `embedding_model` |
| `HISTORY_MAX_MESSAGES` | `20` | `history_max_messages`, at least 4 |
| `RATE_LIMIT_PER_MINUTE` | `30` | `rate_limit_per_minute`, shared by `POST /chat` and `GET /chat/pending` |
| `TURN_WAIT_SECONDS` | `30` | `turn_wait_seconds` |
| `REQUEST_DEADLINE_SECONDS` | `40` | `request_deadline_seconds`: after this time from the start of the `route` node, the graph starts no optional step |
| `CONVERSATION_IDLE_HOURS` | `24` | `conversation_idle_hours` |
| `TICKET_EXPIRY_HOURS` | `24` | `ticket_expiry_hours` |
| `ACTION_EXPIRY_MINUTES` | `15` | `action_expiry_minutes` |
| `RAG_TOP_K` | `5` | `rag_top_k` |
| `RAG_MIN_RELEVANCE` | `0.50` | `rag_min_relevance`, a float from above 0 to 1 |
| `MODEL_TIMEOUT_SECONDS` | `30` | `model_timeout_seconds`, a float |
| `WEB_SEARCH_TIMEOUT_SECONDS` | `10` | `web_search_timeout_seconds`, a float |
| `METRICS_TOKEN` | empty | `metrics_token`: when set, `GET /metrics/prometheus` needs `Authorization: Bearer <value>`; when empty, the route is open |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | empty | `otel_exporter_otlp_endpoint`: the base URL of an OTLP HTTP collector; empty means no trace export |
| `LANGSMITH_TRACING`, `LANGSMITH_API_KEY` | unset | read by the LangSmith SDK |

## Capacity and scaling

One process has 40 server threads by default. General queries, PostgresSaver and merchant turns each have a pool of up to 40 connections.
One merchant runs one request at a time. Between turn attempts, waiting requests hold neither a server thread nor a connection.
A second replica shares Postgres advisory locks, rate counters, replay keys, tickets and history. It has its own queue, threads and pools.
Two processes could demand 240 connections against the database limit of 200. Budget each pool and allow room for other clients before scaling.

## Service level objectives

Over ten minutes keep chat p95 at or below 25 seconds, errors and missing verdicts each at or below 5%, and unconfirmed answers at or below 10%.
Keep Router fallback at or below 5% over the same interval. Keep every open ticket's wait for an attendant at or below 3600 seconds.

## Alerts

Prometheus evaluates these conditions. The last column gives the continuous wait before firing.

| Alert | Fires when | For |
| --- | --- | --- |
| `ChatLatencyP95High` | the p95 latency of chat answers over 10 minutes is above 25 seconds | 10 minutes |
| `ChatErrorRateHigh` | more than 5% of the requests of kind `chat` over 10 minutes end with an error | 10 minutes |
| `SupervisorFailuresHigh` | no supervisor model gave a verdict for more than 5% of chat requests over 10 minutes | 10 minutes |
| `UnconfirmedRateHigh` | more than 10% of chat answers over 10 minutes are the `unconfirmed` text | 10 minutes |
| `OpenTicketWaiting` | an open ticket has had no attendant message for more than 3600 seconds | 5 minutes |
| `RouterFallbackHigh` | the Router used its fallback classifier for more than 5% of chat requests over 10 minutes | 10 minutes |

## Dashboards

At http://127.0.0.1:3000 open **Getnet support**. Start with throughput by route, p50 and p95 latency, error rates and HTTP statuses.
Compare verdicts, repair and fallback events with hourly USD cost. Check the open count and longest ticket wait together.
Grafana enables anonymous Viewer access on loopback. Prometheus at http://127.0.0.1:9090 scrapes `GET /metrics/prometheus` with the metrics token.

## Traces

The monitoring command sets the export endpoint. Open Jaeger at `http://127.0.0.1:16686`, select `getnet-support-agents` and search by `request_id=<id>`.
Each request gives one trace with a `request` span, a `node <name>` span per graph node, a `chat_model` span per model call and a `tool <name>` span per tool call.
The request span stores the route template such as `/metrics/requests/{request_id}`. It omits the submitted path. No span holds message text.

## Runbook

### ChatLatencyP95High

Slow requests affect the upper tail. Compare node and model spans with turn waits and database load. Reduce concurrent traffic while the slow dependency recovers.

### ChatErrorRateHigh

Chat failures exceed the objective. Check health, HTTP statuses and request IDs in logs. Restore database or provider connectivity according to the failing step.

### SupervisorFailuresHigh

Neither configured path produced a verdict for too many requests. Inspect supervisor spans and provider availability. Restore credentials or connectivity and confirm verdicts resume.

### UnconfirmedRateHigh

Too many replies lack confirmation. Compare failed checks, repairs and missing verdicts. Inspect masked evidence with analyst access and correct the failing source or service.

### OpenTicketWaiting

An open ticket has waited too long. List open tickets and check their latest operator messages. Have an operator read the briefing and reply to the merchant.

### RouterFallbackHigh

The Decisions call often raises. Compare fallback events with provider errors and timeouts. Restore access to Decisions and verify the fallback rate drops.

## Data retention

Run `python -m app.cli purge --days N` with a positive age in days. Every expiry runs inside the merchant's turn.
Purge expires overdue tickets before rechecking stale conversations. Open tickets and recent undelivered messages protect history. Busy merchants wait for another run.
Purge also removes old audit entries, old vault rows for merchants without conversations and keys aged at least 24 hours.

## Migrations

Run `uv run --env-file .env python -m app.cli migrate` against the intended database. The migration lock serializes runs. Applied files remain unchanged.
On failure inspect the migration and database availability before restarting. Seed and ingestion require a successful migration.
