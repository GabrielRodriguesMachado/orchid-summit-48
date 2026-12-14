# S20 — Monitoring

## Purpose

An operator of the system starts Prometheus, Grafana and Jaeger with one command, `docker compose -f docker-compose.yml -f ops/compose.monitoring.yml up -d`. Prometheus scrapes `GET /metrics/prometheus` of the application with the bearer token `METRICS_TOKEN` of `.env` and evaluates six alerts. Grafana opens with a provisioned dashboard of traffic, latency, errors, answer quality, cost and tickets. Jaeger receives the traces of S22 and shows each request with its nodes, model calls and tool calls. `docker compose up` without the second file does not start these services.

## Owned files

- `ops/prometheus.yml`, `ops/alerts.yml`
- `ops/grafana/datasources.yml`, `ops/grafana/dashboards.yml`, `ops/grafana/getnet-support.json`
- `ops/compose.monitoring.yml`
- `tests/ops/`

## Requirements

- **REQ-S20-01** `ops/compose.monitoring.yml` has only the top-level keys `services`, with exactly the services `prometheus`, `grafana` and `jaeger` and the entry `app` of REQ-S20-10, and `secrets`, with exactly the secret `metrics_token: {environment: METRICS_TOKEN}`. `docker-compose.yml` names none of the three services, so `docker compose config --services` without the second file lists none of them. Mount paths start with `./ops/`, because Compose resolves them from the directory of the first file.
- **REQ-S20-02** The service `prometheus` has the image `prom/prometheus:v3.17.0`, the port `127.0.0.1:9090:9090`, `secrets: [metrics_token]`, so Compose mounts the token at `/run/secrets/metrics_token`, and two read-only mounts: `./ops/prometheus.yml:/etc/prometheus/prometheus.yml:ro` and `./ops/alerts.yml:/etc/prometheus/alerts.yml:ro`.
- **REQ-S20-03** `ops/prometheus.yml` has exactly the content of the Interface: it scrapes `app:8000` at `/metrics/prometheus` every 15 seconds with `authorization.credentials_file: /run/secrets/metrics_token`, and loads `alerts.yml`. The monitoring services need a non-empty `METRICS_TOKEN` in `.env`.
- **REQ-S20-04** `ops/alerts.yml` has exactly the six rules of the Interface, and `promtool check config` accepts the two files.
- **REQ-S20-05** The service `grafana` has the image `grafana/grafana:13.4.0`, the port `127.0.0.1:3000:3000`, the environment `GF_AUTH_ANONYMOUS_ENABLED: "true"` and `GF_AUTH_ANONYMOUS_ORG_ROLE: Viewer`, and three read-only mounts: `./ops/grafana/datasources.yml:/etc/grafana/provisioning/datasources/getnet-support.yml:ro`, `./ops/grafana/dashboards.yml:/etc/grafana/provisioning/dashboards/getnet-support.yml:ro` and `./ops/grafana/getnet-support.json:/etc/grafana/dashboards/getnet-support.json:ro`.
- **REQ-S20-06** `ops/grafana/datasources.yml` and `ops/grafana/dashboards.yml` have exactly the content of the Interface.
- **REQ-S20-07** `ops/grafana/getnet-support.json` is a dashboard with `uid` `getnet-support`, `title` `Getnet support`, `schemaVersion` `41`, `time` from `now-6h` to `now`, and the ten panels of the panel table, in order, with `id` 1 to 10. Each panel is of type `timeseries`, has the datasource `{"type": "prometheus", "uid": "prometheus"}`, the `gridPos` `{"x": 12 * (index % 2), "y": 8 * (index // 2), "w": 12, "h": 8}` for the index from 0, and one target per expression, with `refId` `A`, then `B`.
- **REQ-S20-08** Every metric name in `ops/alerts.yml` and in the dashboard is a name of the metrics table of the Interface.
- **REQ-S20-10** The service `jaeger` has the image `jaegertracing/jaeger:2.23.0`, the port `127.0.0.1:16686:16686` and no other key; OTLP over HTTP stays on the internal port 4318. The entry `app` holds only `environment: {OTEL_EXPORTER_OTLP_ENDPOINT: "http://jaeger:4318"}`, which Compose merges into the service `app` of S09, so the application exports traces only when the monitoring file is used.
- **REQ-S20-09** With the application running and the monitoring services started, the Prometheus target of the job `getnet-support` reaches the health `up` within 60 seconds, the rules API lists the six alerts, Grafana answers `GET /api/dashboards/uid/getnet-support` with HTTP 200 without a login, and after one request to the application, Jaeger lists `getnet-support-agents` in `GET /api/v3/services` within 30 seconds.

## Interface

Metrics that S14 exports, in the scrape: `getnet_chat_requests_total` (`kind`, `route`, `outcome`), `getnet_chat_latency_seconds_bucket`, `getnet_chat_latency_seconds_sum`, `getnet_chat_latency_seconds_count`, `getnet_chat_events_total` (`event`), `getnet_model_cost_usd_total`, `getnet_http_responses_total` (`status`), `getnet_open_tickets`, `getnet_oldest_ticket_wait_seconds`, the longest time that an open ticket waits since the last message of an operator, or since it opened.

The application is the compose service `app` of S09, which listens on port 8000.

`ops/prometheus.yml`:

```yaml
global:
  scrape_interval: 15s
  evaluation_interval: 15s
rule_files:
  - /etc/prometheus/alerts.yml
scrape_configs:
  - job_name: getnet-support
    metrics_path: /metrics/prometheus
    authorization:
      credentials_file: /run/secrets/metrics_token
    static_configs:
      - targets: ["app:8000"]
```

`ops/alerts.yml`:

```yaml
groups:
  - name: getnet-support
    rules:
      - alert: ChatLatencyP95High
        expr: histogram_quantile(0.95, sum by (le) (rate(getnet_chat_latency_seconds_bucket[10m]))) > 25
        for: 10m
        labels: {severity: warning}
        annotations: {summary: "The p95 latency of chat answers is above 25 seconds."}
      - alert: ChatErrorRateHigh
        expr: sum(rate(getnet_chat_requests_total{kind="chat", outcome="error"}[10m])) / sum(rate(getnet_chat_requests_total{kind="chat"}[10m])) > 0.05
        for: 10m
        labels: {severity: critical}
        annotations: {summary: "More than 5% of chat requests end with an error."}
      - alert: SupervisorFailuresHigh
        expr: sum(rate(getnet_chat_events_total{event="supervisor_failure"}[10m])) / sum(rate(getnet_chat_requests_total{kind="chat"}[10m])) > 0.05
        for: 10m
        labels: {severity: warning}
        annotations: {summary: "No supervisor model gave a verdict for more than 5% of chat requests."}
      - alert: UnconfirmedRateHigh
        expr: sum(rate(getnet_chat_events_total{event="unconfirmed"}[10m])) / sum(rate(getnet_chat_requests_total{kind="chat"}[10m])) > 0.10
        for: 10m
        labels: {severity: warning}
        annotations: {summary: "More than 10% of chat answers are the unconfirmed notice."}
      - alert: OpenTicketWaiting
        expr: getnet_oldest_ticket_wait_seconds > 3600
        for: 5m
        labels: {severity: warning}
        annotations: {summary: "An open ticket has had no attendant message for more than one hour."}
      - alert: RouterFallbackHigh
        expr: sum(rate(getnet_chat_events_total{event="router_fallback"}[10m])) / sum(rate(getnet_chat_requests_total{kind="chat"}[10m])) > 0.05
        for: 10m
        labels: {severity: warning}
        annotations: {summary: "The Router used its fallback classifier for more than 5% of chat requests."}
```

`ops/grafana/datasources.yml`:

```yaml
apiVersion: 1
datasources:
  - name: Prometheus
    uid: prometheus
    type: prometheus
    access: proxy
    url: http://prometheus:9090
    isDefault: true
```

`ops/grafana/dashboards.yml`:

```yaml
apiVersion: 1
providers:
  - name: getnet-support
    type: file
    options:
      path: /etc/grafana/dashboards
```

Panels of the dashboard:

| Id | Title | Expressions |
| --- | --- | --- |
| 1 | Chat requests per minute by route | `sum by (route) (rate(getnet_chat_requests_total{kind="chat"}[5m])) * 60` |
| 2 | Chat latency p50 and p95 (seconds) | `histogram_quantile(0.5, sum by (le) (rate(getnet_chat_latency_seconds_bucket[5m])))`; `histogram_quantile(0.95, sum by (le) (rate(getnet_chat_latency_seconds_bucket[5m])))` |
| 3 | Chat error rate | `sum(rate(getnet_chat_requests_total{kind="chat", outcome="error"}[5m])) / sum(rate(getnet_chat_requests_total{kind="chat"}[5m]))` |
| 4 | Refused, escalated, repaired and unconfirmed per minute | `sum by (event) (rate(getnet_chat_events_total{event=~"refused\|escalated\|repaired\|unconfirmed"}[5m])) * 60` |
| 5 | Supervisor verdicts per minute | `sum by (event) (rate(getnet_chat_events_total{event=~"verdict_.*\|supervisor_failure"}[5m])) * 60` |
| 6 | Model cost per hour (USD) | `sum(rate(getnet_model_cost_usd_total[1h])) * 3600` |
| 7 | HTTP responses per minute by status | `sum by (status) (rate(getnet_http_responses_total[5m])) * 60` |
| 8 | Open tickets | `getnet_open_tickets` |
| 9 | Longest ticket wait for an attendant (minutes) | `getnet_oldest_ticket_wait_seconds / 60` |
| 10 | Clarifications, partial answers, attendant offers, merchant exits and Router fallbacks per minute | `sum by (event) (rate(getnet_chat_events_total{event=~"clarified\|partial_answer\|handoff_offered\|handoff_left\|router_fallback"}[5m])) * 60` |

In the panel table, `\|` is the character `|` of the expression.

## Tests

`tests/ops/test_monitoring.py`. The unit tests read the files with `yaml` and `json` and start no container.

- `test_req_s20_01_monitoring_file_holds_its_services`: `yaml` reads `ops/compose.monitoring.yml`: the two top-level keys, the four service entries and the secret `metrics_token` with `environment: METRICS_TOKEN`; `docker-compose.yml` has no service `prometheus`, `grafana` or `jaeger`, and no `depends_on` or `profiles` key names them; every mount source starts with `./ops/`.
- `test_req_s20_02_prometheus_service`: image, port, secret and mounts as in the requirement, and no other key than `image`, `ports`, `secrets` and `volumes`.
- `test_req_s20_03_prometheus_config`, `test_req_s20_04_alert_rules`, `test_req_s20_06_grafana_provisioning`: the parsed files equal the parsed Interface blocks, which the test holds as literal texts.
- `test_req_s20_05_grafana_service`: image, port, environment and mounts as in the requirement.
- `test_req_s20_07_dashboard_panels`: `uid`, `title`, `schemaVersion`, `time`; the titles and the expressions of the panel table in order; each panel's type, datasource and `gridPos`.
- `test_req_s20_08_metric_names_are_exported`: every token of the form `getnet_[a-z_]+` in the two files is in the metrics list; counter-proof: the check on the text `rate(getnet_unknown_total[5m])` fails.
- `test_req_s20_09_stack_scrapes_and_serves_dashboard`, marker `integration`: it expects the stack of the Acceptance to run; it polls `http://127.0.0.1:9090/api/v1/targets` for 60 seconds, reads `/api/v1/rules`, reads the dashboard from `http://127.0.0.1:3000`, sends `GET /operator/tickets` without a token to the application, and polls `http://127.0.0.1:16686/api/v3/services` for 30 seconds, with `httpx`.
- `test_req_s20_10_jaeger_and_app_entry`: the image, the one port and no other key of `jaeger`; the entry `app` has only `environment` with the one variable.

## Acceptance

```bash
docker compose -f docker-compose.yml -f ops/compose.monitoring.yml config --quiet
docker compose -f docker-compose.yml -f ops/compose.monitoring.yml run --rm --no-deps --entrypoint promtool prometheus check config /etc/prometheus/prometheus.yml
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run pytest -q tests/ops tests/test_repository_rules.py
docker compose up --build --wait
docker compose -f docker-compose.yml -f ops/compose.monitoring.yml up -d
uv run pytest -q -m integration tests/ops
```

`promtool` prints `SUCCESS` for the configuration and for the six rules.

## Out of scope

- Alertmanager and notifications: the alerts are visible on the Prometheus page `/alerts`.
- Grafana users, login and alerting; the port binds to `127.0.0.1` only, and anonymous users only read.
- Persistent Prometheus or Grafana data: both start empty.
- Logs in these tools, persistent traces in Jaeger (memory storage, empty at each start), and a Grafana data source for Jaeger.
- A monitoring stack without `METRICS_TOKEN`: with the variable empty, Compose mounts no secret file and the target stays down. In production, `GET /metrics/prometheus` is also reachable only from the internal network.

## Measured facts

- With `-f docker-compose.yml -f ops/compose.monitoring.yml`, Compose resolved the mount source `./ops/prometheus.yml` of the second file to `<project>/ops/prometheus.yml`, and `config --services` without the second file listed only the services of the first.
- Prometheus 3.17.0 with `authorization.credentials_file` and a Compose secret `environment: METRICS_TOKEN` (Compose 5.5.1, value from `.env`) sent `Authorization: Bearer <value>`, and the target was `up`. The secret file held the value without a line break.
- With `METRICS_TOKEN` empty, Compose created no file under `/run/secrets`, `config --quiet` still passed, and the target was `down` with a read error.
- Prometheus 3.17.0 does not expand `${METRICS_TOKEN}` in `authorization.credentials`: it sent the text literally, and the target got HTTP 401.
- Compose 5.5.1 merged `environment` of the entry `app` of the second file into the service `app` of the first, beside its `env_file`; without the second file the variable was absent.
- `jaegertracing/jaeger:2.23.0` was ready on port 16686 in 2 to 5 seconds, received OTLP over HTTP on port 4318, and listed the service in `GET /api/v3/services`; `/api/services` answered 404.
- `promtool` of `prom/prometheus:v3.17.0` accepted the two files: `SUCCESS: 6 rules found`.
- Prometheus 3.17.0 scraped `prometheus-client` 0.26.0 (`text/plain; version=1.0.0`) with the health `up`, and the rules API listed the alerts of the file.
- The image `prom/prometheus:v3.17.0` runs as the user `nobody` and has `wget`; its entrypoint is `/bin/prometheus`.
- `grafana/grafana:13.4.0` with the three mounts was ready after 4 seconds; an anonymous `GET /api/dashboards/uid/getnet-support` and `GET /api/datasources/uid/prometheus` both worked with a dashboard JSON that has only `uid`, `title`, `schemaVersion` 41, `time` and `panels`.
