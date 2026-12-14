import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "Dockerfile").read_text()
LINES = DOCKERFILE.splitlines()
JOBS = ("migrate", "seed", "ingest")
CREATE_ENV = "[ -f .env ] || cp .env.example .env"
ADD_KEYS = r"""docker compose run --rm --no-deps app python -m app.cli keys | while IFS= read -r line; do grep -q "^${line%%=*}=" .env || printf '%s\n' "$line" >> .env; done"""


@pytest.fixture
def services():
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]


def test_req_s09_01_base_image_uv_and_unbuffered_output():
    def check(text):
        lines = text.splitlines()
        assert lines[0] == "FROM python:3.12-slim-bookworm"
        assert "COPY --from=ghcr.io/astral-sh/uv:0.12.19 /uv /usr/local/bin/uv" in lines
        assert any("PYTHONUNBUFFERED=1" in line.split() for line in lines if line.startswith("ENV "))

    check(DOCKERFILE)
    with pytest.raises(AssertionError):
        check(DOCKERFILE.replace("uv:0.12.19", "uv:latest"))


def test_req_s09_02_dependencies_are_installed_before_the_code():
    manifests = "COPY pyproject.toml uv.lock ./"
    sync = LINES.index("RUN uv sync --frozen --no-dev --no-cache")
    assert LINES.index(manifests) < sync
    assert [line for line in LINES[:sync] if line.startswith("COPY ") and "--from" not in line] == [manifests]


def test_req_s09_03_image_holds_only_app_db_and_snapshot():
    assert "WORKDIR /app" in LINES
    assert [line for line in LINES if line.startswith("COPY ") and "--from" not in line] == [
        "COPY pyproject.toml uv.lock ./",
        "COPY app/ app/",
        "COPY db/ db/",
        "COPY snapshot/ snapshot/",
    ]
    assert any(line.startswith('ENV PATH="/app/.venv/bin:$PATH"') for line in LINES)


def test_req_s09_04_process_is_not_root():
    user = max(i for i, line in enumerate(LINES) if line.startswith("USER "))
    assert LINES[user] == "USER appuser"
    assert "RUN useradd --create-home appuser" in LINES[:user]
    assert not any(line.startswith(("COPY ", "RUN ")) for line in LINES[user:])


def test_req_s09_05_default_command_is_replaceable():
    assert [line for line in LINES if line.startswith("CMD ")] == [
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]'
    ]
    assert not any(line.startswith("ENTRYPOINT") for line in LINES)


def test_req_s09_13_image_health_check_equals_compose(services):
    health = services["app"]["healthcheck"]

    def check(text):
        lines = text.splitlines()
        [probe] = [line for line in lines if line.startswith("HEALTHCHECK ")]
        assert lines.index(probe) < next(i for i, line in enumerate(lines) if line.startswith("CMD "))
        options, command = probe.split(" CMD ")
        assert json.loads(command) == health["test"][1:]
        assert options.split()[1:] == [f"--{key}={health[key]}" for key in ("interval", "timeout", "retries")]

    check(DOCKERFILE)
    with pytest.raises(AssertionError):
        check(DOCKERFILE.replace("--retries=30", "--retries=3"))


def test_req_s09_06_dockerignore_lines():
    expected = ".git .venv **/.env **/__pycache__ **/*_cache tests/ specs/ docs/ evaluation/ ops/ .github/"
    assert (ROOT / ".dockerignore").read_text().splitlines() == expected.split()


def test_req_s09_07_services_share_image_env_file_and_database_url(services):
    def check(data):
        for name in (*JOBS, "app"):
            service = data[name]
            assert service["build"] == "."
            assert service["image"] == "getnet-support-agents:local"
            assert service["env_file"] == ".env"
            assert service["environment"] == {
                "DATABASE_URL": "postgresql://getnet:getnet@db:5432/getnet",
                "AUTH_PRIVATE_KEY": "",
            }
            assert "volumes" not in service and "profiles" not in service

    check(services)
    environment = services["app"]["environment"].copy()
    del environment["AUTH_PRIVATE_KEY"]
    with pytest.raises(AssertionError):
        check(services | {"app": services["app"] | {"environment": environment}})


def test_req_s09_08_one_shot_services_run_cli_commands(services):
    for name in JOBS:
        assert services[name]["command"] == f"python -m app.cli {name}"
        assert services[name]["restart"] == "no"
        assert services[name]["healthcheck"] == {"disable": True}
    assert "command" not in services["app"]
    assert "restart" not in services["app"]


def test_req_s09_09_start_order(services):
    healthy = {"condition": "service_healthy"}
    completed = {"condition": "service_completed_successfully"}

    def check(data):
        assert data["migrate"]["depends_on"] == {"db": healthy}
        for name in ("seed", "ingest"):
            assert data[name]["depends_on"] == {"migrate": completed}
        assert data["app"]["depends_on"] == {"seed": completed, "ingest": completed}

    check(services)
    with pytest.raises(AssertionError):
        check(services | {"app": services["app"] | {"depends_on": {"db": healthy}}})


def test_req_s09_10_app_port_and_health_check(services):
    def check(app):
        assert app["ports"] == ["127.0.0.1:8000:8000"]
        assert app["healthcheck"] == {
            "test": [
                "CMD",
                "python",
                "-c",
                "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)",
            ],
            "interval": "2s",
            "timeout": "5s",
            "retries": 30,
        }
        assert app["stop_grace_period"] == "90s"

    check(services["app"])
    with pytest.raises(AssertionError):
        check(services["app"] | {"ports": ["8000:8000"]})


def test_req_s09_11_default_start_has_five_services(services):
    def check(data):
        assert set(data) == {"db", "migrate", "seed", "ingest", "app"}
        assert all("profiles" not in service for service in data.values())

    check(services)
    with pytest.raises(AssertionError):
        check(services | {"extra": {}})


def test_req_s09_12_setup_commands_keep_stored_keys(tmp_path):
    names = ["PII_ENCRYPTION_KEY", "AUTH_PRIVATE_KEY", "AUTH_PUBLIC_KEY", "METRICS_TOKEN"]
    (tmp_path / ".env.example").write_text("SETTING=example\n")
    docker = tmp_path / "docker"
    docker.write_text("".join(f'echo "{name}=fake-$$"\n' for name in names))
    docker.chmod(0o700)
    env = tmp_path / ".env"

    def setup():
        subprocess.run(
            ["bash", "-c", CREATE_ENV + "\n" + ADD_KEYS],
            cwd=tmp_path,
            env={"PATH": f"{tmp_path}:{os.defpath}"},
            check=True,
        )
        return env.read_text()

    first = setup()
    assert first.startswith("SETTING=example\n")
    assert [line.split("=")[0] for line in first.splitlines()[1:]] == names
    assert setup() == first
    stored = "AUTH_PRIVATE_KEY=private\nAUTH_PUBLIC_KEY=public\nPII_ENCRYPTION_KEY=stored\n"
    env.write_text(stored)
    updated = setup()
    assert updated.startswith(stored + "METRICS_TOKEN=fake-")
    assert len(updated.splitlines()) == 4
