# Share admission state in Postgres

## Context

Replicas must serialize merchant work and recognize the same repeats.

## Options

- Maintain a separate coordination store.
- Use advisory locks, counters and replay rows in Postgres.

## Measurement

In S12 the local queue preserved arrival order in 20 of 20 rounds versus 9 of 10 without it. Concurrent rate calls returned all 35 distinct counts. A separate store was unmeasured.

## Decision

Use Postgres for turns, rate limits and idempotency. A key never executes twice in its 24-hour lifetime. An unfinished repeat gets HTTP 409. Holding a turn consumes a dedicated connection.
