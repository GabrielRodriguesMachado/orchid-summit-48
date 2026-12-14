# S09 — Docker

## Purpose

An operator who has only Docker gets the whole system with one command: `docker compose up --build --wait` starts the database, applies the schema migrations, loads the sample data, ingests the knowledge base and starts the API. The command returns when `GET /health` answers. The same image runs every command of `app/cli.py`, so the quick start needs no Python on the host.

## Owned files

- `Dockerfile`
- `.dockerignore`
- `docker-compose.yml`: the services `migrate`, `seed`, `ingest` and `app`. The top-level `name`, the `db` service and its volume belong to S00. The file has no other service: the monitoring services of S20 live in `ops/compose.monitoring.yml`.
- `tests/docker/test_docker.py`

## Requirements

### Image

- **REQ-S09-01** The `Dockerfile` starts from the image `python:3.12-slim-bookworm`, takes the `uv` binary from the image `ghcr.io/astral-sh/uv:0.12.19`, and sets `PYTHONUNBUFFERED=1`, so each log line leaves the container when it is written.
- **REQ-S09-02** The `Dockerfile` copies `pyproject.toml` and `uv.lock` and runs `uv sync --frozen --no-dev --no-cache` before it copies any other path, so a code change does not install the dependencies again.
- **REQ-S09-03** The image holds `app/`, `db/` and `snapshot/` under the work directory `/app`, and `/app/.venv/bin` is the first entry of `PATH`. No other path of the repository is copied.
- **REQ-S09-04** The process runs as the user `appuser`, which is not root. The `USER` line comes after every `COPY` and `RUN` line.
- **REQ-S09-05** The default command is `CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]`. The `Dockerfile` has no `ENTRYPOINT`, so a compose service and `docker compose run` replace the command.
- **REQ-S09-13** The `Dockerfile` has one `HEALTHCHECK` line, before the `CMD` line. Its command, interval, timeout and retries are equal to the health check of the `app` service, so a container that runs the default command outside Compose also reports its health.
- **REQ-S09-06** `.dockerignore` has the lines of the Interface. So no `.env` file, cache, test, spec, document, evaluation file or workflow enters the build context.

### Compose services

- **REQ-S09-07** Each of the four services has `build: .`, `image: getnet-support-agents:local`, `env_file: .env` and the environment values `DATABASE_URL: postgresql://getnet:getnet@db:5432/getnet` and `AUTH_PRIVATE_KEY: ""`. The empty value replaces the one of `.env`, so no service of the stack holds the key that signs tokens: only the `token` command of the Interface receives it. None has a volume, a profile or another environment value.
- **REQ-S09-08** `migrate` runs `python -m app.cli migrate`, `seed` runs `python -m app.cli seed`, and `ingest` runs `python -m app.cli ingest`. Each of the three has `restart: "no"` and `healthcheck: {disable: true}`: a one-shot command has no health route, so its container never shows the state `unhealthy`. `app` has no `command`.
- **REQ-S09-09** `migrate` depends on `db` with the condition `service_healthy`. `seed` and `ingest` depend only on `migrate`, with the condition `service_completed_successfully`. `app` depends only on `seed` and `ingest`, with the same condition. So when a migration, the seed or the ingestion fails, `app` does not start.
- **REQ-S09-10** `app` publishes exactly one port, `127.0.0.1:8000:8000`, so only the host reaches the API. It has the health check of the Interface, which calls `GET /health` with the Python of the image, and `stop_grace_period: 90s`: a request in progress ends before the container stops.
- **REQ-S09-11** The services of `docker-compose.yml` are exactly `db`, `migrate`, `seed`, `ingest` and `app`, and none has a profile: `docker compose up` starts these five and no other.
- **REQ-S09-12** The first two commands of the Interface are safe to run again. The first one copies `.env.example` only when `.env` does not exist. The second one appends a line of `keys` only when `.env` has no line that starts with the same name, so it adds a missing value and never changes a stored one: a new key would make the vault of S01 unreadable.

## Interface

### `Dockerfile`

```dockerfile
FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.12.19 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache
COPY app/ app/
COPY db/ db/
COPY snapshot/ snapshot/
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
RUN useradd --create-home appuser
USER appuser
HEALTHCHECK --interval=2s --timeout=5s --retries=30 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

### `.dockerignore`

```text
.git
.venv
**/.env
**/__pycache__
**/*_cache
tests/
specs/
docs/
evaluation/
ops/
.github/
```

### Services

| Service | Command | Starts after | Restart | Health check |
| --- | --- | --- | --- | --- |
| `migrate` | `python -m app.cli migrate` | `db` is healthy | `"no"` | disabled |
| `seed` | `python -m app.cli seed` | `migrate` completed successfully | `"no"` | disabled |
| `ingest` | `python -m app.cli ingest` | `migrate` completed successfully | `"no"` | disabled |
| `app` | the default command of the image | `seed` and `ingest` completed successfully | not set | the one below |

- The four services share their common keys through one YAML anchor. Each service still shows the keys of REQ-S09-07 after `yaml.safe_load` resolves the anchor.
- `seed` runs on every start, so the sample dates follow the day of the start. `migrate` applies only the files that are not applied yet. `ingest` does nothing when the knowledge base did not change, as S03 defines. The data of `db` stays in the volume of S00 between starts.
- The health check of `app`, which has the same values as the `HEALTHCHECK` line of the `Dockerfile`:

```yaml
healthcheck:
  test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]
  interval: 2s
  timeout: 5s
  retries: 30
```

### Commands that an operator runs

```bash
[ -f .env ] || cp .env.example .env
docker compose run --rm --no-deps app python -m app.cli keys | while IFS= read -r line; do grep -q "^${line%%=*}=" .env || printf '%s\n' "$line" >> .env; done
docker compose up --build --wait
TOKEN=$(docker compose run --rm --no-deps -e AUTH_PRIVATE_KEY app python -m app.cli token --role merchant --subject cliente1988)
```

The operator sets `OPENAI_API_KEY` and `TAVILY_API_KEY` in `.env` before the third command. The second command reads the four lines that `keys` prints, `PII_ENCRYPTION_KEY=`, `AUTH_PRIVATE_KEY=`, `AUTH_PUBLIC_KEY=` and `METRICS_TOKEN=`, and appends each one whose name `.env` does not have yet. `.env.example` holds these four names only in a comment, so each name is in `.env` once. The two `AUTH_` lines are one key pair, so `.env` must have both or neither before the command. The fourth command puts a merchant token in the shell variable `TOKEN`: `-e AUTH_PRIVATE_KEY` without a value gives this one command the key of `.env`, and Compose writes its own lines to stderr, so the variable gets only the token.

## Tests

Unit tests in `tests/docker/test_docker.py`. They read the three files as text and `docker-compose.yml` with `yaml.safe_load`. They start no container, and they read no file that another spec than S00 owns.

- `test_req_s09_01_base_image_uv_and_unbuffered_output`: the `FROM` line, the `COPY --from` line with the `uv` version, and an `ENV` line with `PYTHONUNBUFFERED=1`. Counter-proof: a text with the tag `uv:latest` fails the same check function.
- `test_req_s09_02_dependencies_are_installed_before_the_code`: the line of `uv sync` comes after the `COPY` of `pyproject.toml uv.lock` and before every other `COPY` of a repository path.
- `test_req_s09_03_image_holds_only_app_db_and_snapshot`: the sources of the `COPY` lines without `--from` are `pyproject.toml`, `uv.lock`, `app/`, `db/` and `snapshot/`; the `PATH` line starts with `/app/.venv/bin`.
- `test_req_s09_04_process_is_not_root`: the last `USER` line names `appuser`, and no `COPY` or `RUN` line follows it.
- `test_req_s09_05_default_command_is_replaceable`: the `CMD` line is equal to the requirement, and no line starts with `ENTRYPOINT`.
- `test_req_s09_13_image_health_check_equals_compose`: the file has one `HEALTHCHECK` line, before `CMD`. The JSON list after `CMD` on that line is equal to the `test` list of `app` without its first item, and the three options are equal to `interval`, `timeout` and `retries`. Counter-proof: a `Dockerfile` text with `--retries=3` fails the same check function.
- `test_req_s09_06_dockerignore_lines`: each line of the Interface is a line of the file.
- `test_req_s09_07_services_share_image_env_file_and_database_url`: for each of the four services; the environment of each one has the two names, and `AUTH_PRIVATE_KEY` is the empty text; none has `volumes` or `profiles`. Counter-proof: a copy of the data where `app` has no `AUTH_PRIVATE_KEY` fails the same check function.
- `test_req_s09_08_one_shot_services_run_cli_commands`: the three commands, `restart` and the disabled health check; `app` has no `command`.
- `test_req_s09_09_start_order`: the dependency names and the condition of each one. Counter-proof inside the test: a copy of the data where `app` depends on `db` only fails the same check function.
- `test_req_s09_10_app_port_and_health_check`: the port list is `["127.0.0.1:8000:8000"]`; the four keys of the health check; `stop_grace_period` is `90s`. Counter-proof: a copy of the data with the port `8000:8000` fails the same check function.
- `test_req_s09_12_setup_commands_keep_stored_keys`: the test runs the first two commands of the Interface with `bash` in a temporary folder, with a sample `.env.example` and a fake `docker` on `PATH` that prints four new key lines at each call. Two runs give the same `.env`, with each of the four names once. With an `.env` that has `AUTH_PRIVATE_KEY`, `AUTH_PUBLIC_KEY` and `PII_ENCRYPTION_KEY` and no `METRICS_TOKEN`, the three values stay and one line `METRICS_TOKEN=` is added. The test holds the two commands as constants, equal to the lines of the Interface of this spec. It reads no file of another spec: S10 checks that `README.md` has the commands.
- `test_req_s09_11_default_start_has_five_services`: the service names of the file are the five names, and no service has `profiles`. A copy of the data with a sixth service fails the same check function.

## Acceptance

```bash
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run --env-file .env pytest -q tests/docker tests/test_repository_rules.py
docker compose config --quiet
docker compose build
docker run --rm getnet-support-agents:local python -c "import app.main, app.cli"
docker run --rm getnet-support-agents:local python -c "import pathlib; print(pathlib.Path('snapshot/index.json').stat().st_size, len(list(pathlib.Path('snapshot/pages').glob('*.html'))), len(list(pathlib.Path('db/migrations').glob('*.sql'))))"
docker run --rm --entrypoint id getnet-support-agents:local -u
docker compose run --rm --no-deps app python -m app.cli keys
```

- `docker compose config` accepts the file, and the build ends.
- The import command ends without an error and without any environment variable: no module needs a key at import.
- The fourth `docker` command prints three numbers above zero: the snapshot index, the pages of `snapshot/pages/` and the migration files are in the image.
- The user id that the fifth command prints is not `0`.
- The last command prints exactly four lines, and it starts no other service.

These commands do not start the stack. `docker compose up --build --wait` is the first acceptance command of the scenarios of S10.

## Out of scope

- The `db` service, its volume and the migration files, which belong to S00. The monitoring services, which belong to S20 and live in `ops/compose.monitoring.yml`.
- A `tiktoken` cache in the image. The `ingest` and `app` containers need outbound network to `api.openai.com`, `api.tavily.com`, `api.anthropic.com` and `openaipublic.blob.core.windows.net`.
- A restart policy, a replica count, and a reverse proxy that publishes `app` outside the host.
- A multi-stage build.
- A registry for the image. The image name is local.
- Continuous integration, which belongs to S18.

## Measured facts

- The `Dockerfile` of the Interface without the `db/` line and without `PYTHONUNBUFFERED` was built with `uv` 0.12.19: `python` is `/app/.venv/bin/python`, `import app.main, app.cli` works without any environment variable, and the user id is `1000`.
- With `build: .` and the same `image` name in every service, `docker compose build` builds 1 image.
- Docker Compose 5.5.1 accepts a file with the `db` service of S00 and the four services of this spec joined by one anchor: `docker compose config --services` lists 5 services.
- `docker compose run --rm app <command>` starts the dependencies of `app` first. With a dependency that ends with code 1, the command does not run, the exit code is 1, and nothing is written to stdout. With `--no-deps`, only the command runs.
- With `--no-deps` and stdout appended to a file, the file gets only the 2 lines that the command printed. Compose writes its own progress lines to stderr.
- The first two commands of the Interface, with a command that prints new key lines at each call: two runs gave the same `.env`, and an `.env` without one of the names kept its values and got the missing name once.
- With `AUTH_PRIVATE_KEY: ""` in the shared `environment` and the key in `.env`: a running service and `docker compose run` got an empty value, and `docker compose run --rm --no-deps -e AUTH_PRIVATE_KEY` gave its command the value of `.env`. With stdout in a shell variable, the variable held only the line that the command printed.
- The highest latency of a request in 4,980 recorded requests was 54.6 seconds, under the grace period of `app`.
- When `.env` is missing, `docker compose config` stops with `env file ... not found`, also for a command that names another service.
- `urlopen` raises for HTTP 503, so the container of `app` is healthy only when the database answers. `docker compose up -d --build --wait` returned with `app` healthy after `seed` and `ingest` ended with code 0.
- An image with a `HEALTHCHECK` line and a one-shot service that inherits it and runs for 15 seconds: the container became `unhealthy` while it ran, and `docker compose up -d --build --wait` still returned code 0 after the service ended. With `healthcheck: {disable: true}`, the same start returned code 0 and the container had no health state.
- The image `pgvector/pgvector:0.8.7-pg17` reports ready after about 2 seconds.
- `OpenAIEmbeddings` downloads the `tiktoken` table on its first use, so the `ingest` container needs outbound network.
