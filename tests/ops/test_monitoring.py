import json
import re
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
OPS = ROOT / "ops"

PROMETHEUS = """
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
"""

ALERTS = """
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
"""

DATASOURCES = """
apiVersion: 1
datasources:
  - name: Prometheus
    uid: prometheus
    type: prometheus
    access: proxy
    url: http://prometheus:9090
    isDefault: true
"""

DASHBOARDS = """
apiVersion: 1
providers:
  - name: getnet-support
    type: file
    options:
      path: /etc/grafana/dashboards
"""


def monitoring():
    return yaml.safe_load((OPS / "compose.monitoring.yml").read_text())


def test_req_s20_01_monitoring_file_holds_its_services():
    config = monitoring()
    names = {"prometheus", "grafana", "jaeger"}
    assert config.keys() == {"services", "secrets"}
    assert config["services"].keys() == names | {"app"}
    assert config["secrets"] == {"metrics_token": {"environment": "METRICS_TOKEN"}}
    for service in config["services"].values():
        for mount in service.get("volumes", []):
            assert mount.startswith("./ops/")
    base = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    assert names.isdisjoint(base)
    for service in base.values():
        assert names.isdisjoint(service.get("depends_on", []))
        assert names.isdisjoint(service.get("profiles", []))


def test_req_s20_02_prometheus_service():
    assert monitoring()["services"]["prometheus"] == {
        "image": "prom/prometheus:v3.17.0",
        "ports": ["127.0.0.1:9090:9090"],
        "secrets": ["metrics_token"],
        "volumes": [
            "./ops/prometheus.yml:/etc/prometheus/prometheus.yml:ro",
            "./ops/alerts.yml:/etc/prometheus/alerts.yml:ro",
        ],
    }


def test_req_s20_03_prometheus_config():
    assert yaml.safe_load((OPS / "prometheus.yml").read_text()) == yaml.safe_load(PROMETHEUS)


def test_req_s20_04_alert_rules():
    assert yaml.safe_load((OPS / "alerts.yml").read_text()) == yaml.safe_load(ALERTS)


def test_req_s20_05_grafana_service():
    assert monitoring()["services"]["grafana"] == {
        "image": "grafana/grafana:13.4.0",
        "ports": ["127.0.0.1:3000:3000"],
        "environment": {"GF_AUTH_ANONYMOUS_ENABLED": "true", "GF_AUTH_ANONYMOUS_ORG_ROLE": "Viewer"},
        "volumes": [
            "./ops/grafana/datasources.yml:/etc/grafana/provisioning/datasources/getnet-support.yml:ro",
            "./ops/grafana/dashboards.yml:/etc/grafana/provisioning/dashboards/getnet-support.yml:ro",
            "./ops/grafana/getnet-support.json:/etc/grafana/dashboards/getnet-support.json:ro",
        ],
    }


def test_req_s20_06_grafana_provisioning():
    assert yaml.safe_load((OPS / "grafana/datasources.yml").read_text()) == yaml.safe_load(DATASOURCES)
    assert yaml.safe_load((OPS / "grafana/dashboards.yml").read_text()) == yaml.safe_load(DASHBOARDS)


def test_req_s20_07_dashboard_panels():
    dashboard = json.loads((OPS / "grafana/getnet-support.json").read_text())
    assert dashboard["uid"] == "getnet-support"
    assert dashboard["title"] == "Getnet support"
    assert dashboard["schemaVersion"] == 41
    assert dashboard["time"] == {"from": "now-6h", "to": "now"}
    expected = [
        (
            "Chat requests per minute by route",
            'sum by (route) (rate(getnet_chat_requests_total{kind="chat"}[5m])) * 60',
        ),
        (
            "Chat latency p50 and p95 (seconds)",
            "histogram_quantile(0.5, sum by (le) (rate(getnet_chat_latency_seconds_bucket[5m])))",
            "histogram_quantile(0.95, sum by (le) (rate(getnet_chat_latency_seconds_bucket[5m])))",
        ),
        (
            "Chat error rate",
            'sum(rate(getnet_chat_requests_total{kind="chat", outcome="error"}[5m])) / sum(rate(getnet_chat_requests_total{kind="chat"}[5m]))',
        ),
        (
            "Refused, escalated, repaired and unconfirmed per minute",
            'sum by (event) (rate(getnet_chat_events_total{event=~"refused|escalated|repaired|unconfirmed"}[5m])) * 60',
        ),
        (
            "Supervisor verdicts per minute",
            'sum by (event) (rate(getnet_chat_events_total{event=~"verdict_.*|supervisor_failure"}[5m])) * 60',
        ),
        ("Model cost per hour (USD)", "sum(rate(getnet_model_cost_usd_total[1h])) * 3600"),
        ("HTTP responses per minute by status", "sum by (status) (rate(getnet_http_responses_total[5m])) * 60"),
        ("Open tickets", "getnet_open_tickets"),
        ("Longest ticket wait for an attendant (minutes)", "getnet_oldest_ticket_wait_seconds / 60"),
        (
            "Clarifications, partial answers, attendant offers, merchant exits and Router fallbacks per minute",
            'sum by (event) (rate(getnet_chat_events_total{event=~"clarified|partial_answer|handoff_offered|handoff_left|router_fallback"}[5m])) * 60',
        ),
    ]
    for index, (panel, (title, *expressions)) in enumerate(zip(dashboard["panels"], expected, strict=True)):
        assert panel["id"] == index + 1
        assert panel["title"] == title
        assert panel["type"] == "timeseries"
        assert panel["datasource"] == {"type": "prometheus", "uid": "prometheus"}
        assert panel["gridPos"] == {"x": 12 * (index % 2), "y": 8 * (index // 2), "w": 12, "h": 8}
        assert panel["targets"] == [{"refId": "AB"[i], "expr": expr} for i, expr in enumerate(expressions)]


def test_req_s20_08_metric_names_are_exported():
    exported = {
        "getnet_chat_requests_total",
        "getnet_chat_latency_seconds_bucket",
        "getnet_chat_latency_seconds_sum",
        "getnet_chat_latency_seconds_count",
        "getnet_chat_events_total",
        "getnet_model_cost_usd_total",
        "getnet_http_responses_total",
        "getnet_open_tickets",
        "getnet_oldest_ticket_wait_seconds",
    }

    def unknown_metrics(text: str) -> set[str]:
        return set(re.findall(r"getnet_[a-z_]+", text)) - exported

    for path in (OPS / "alerts.yml", OPS / "grafana/getnet-support.json"):
        assert not unknown_metrics(path.read_text())
    assert unknown_metrics("rate(getnet_unknown_total[5m])") == {"getnet_unknown_total"}


def poll(url: str, seconds: int, ready: Callable[[dict], bool]):
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            response = httpx.get(url, timeout=remaining)
        except httpx.TransportError:
            pass
        else:
            if response.status_code == 200 and ready(response.json()):
                return
        time.sleep(1)
    pytest.fail(f"{url} did not become ready within {seconds} seconds")


@pytest.mark.integration
def test_req_s20_09_stack_scrapes_and_serves_dashboard():
    prometheus = "http://127.0.0.1:9090/api/v1"
    poll(
        f"{prometheus}/targets",
        60,
        lambda body: any(
            target["labels"]["job"] == "getnet-support" and target["health"] == "up"
            for target in body["data"]["activeTargets"]
        ),
    )
    groups = httpx.get(f"{prometheus}/rules").raise_for_status().json()["data"]["groups"]
    alerts = [rule["name"] for group in groups for rule in group["rules"] if rule["type"] == "alerting"]
    assert sorted(alerts) == sorted(rule["alert"] for rule in yaml.safe_load(ALERTS)["groups"][0]["rules"])
    assert httpx.get("http://127.0.0.1:3000/api/dashboards/uid/getnet-support").status_code == 200
    assert httpx.get("http://127.0.0.1:8000/operator/tickets").status_code == 401
    poll("http://127.0.0.1:16686/api/v3/services", 30, lambda body: "getnet-support-agents" in body.get("services", []))


def test_req_s20_10_jaeger_and_app_entry():
    services = monitoring()["services"]
    assert services["jaeger"] == {"image": "jaegertracing/jaeger:2.23.0", "ports": ["127.0.0.1:16686:16686"]}
    assert services["app"] == {"environment": {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://jaeger:4318"}}
