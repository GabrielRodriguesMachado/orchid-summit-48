# Engineering rules

These rules apply to every change in this repository. Each change implements a spec from `specs/`.

## The spec is the contract

- Implement only what the spec asks. An improvement outside the spec is a proposal for the spec, not code.
- The contract of a spec is its numbered requirements, `REQ-S<NN>-<MM>`, and its "Interface" section. Implement every requirement.
- If a restriction of the spec blocks a requirement of the same spec, do not work around the restriction. The spec changes first.
- A change creates and changes only the files listed under "Owned files" in its spec.
- `pyproject.toml`, `uv.lock`, `app/common/`, `tests/conftest.py`, `db/migrations/` and `docker-compose.yml` change only through the spec that owns them. A new dependency, a new setting, a new table or a contract change is a change of that spec. A schema change is a new migration file, never an edit of an applied one.

## Smallest implementation

- Before a commit, check every function, parameter, field and branch that the diff adds. Each one needs a caller in production code or a requirement in the spec. Otherwise remove it.
- Keep the existing failure policy. Do not add a retry, a fallback or a recovery path without a requirement in the spec.
- Do not create an abstraction for a future use.

## Language

- Everything in this repository is in English: names of variables, functions and files, docstrings, prompts, log events, commit messages and documents.
- Exceptions are content, not code: the fixed texts in Portuguese and Spanish, Portuguese product names such as "Get Clássica", the snapshot pages and the sample data.

## Code rules

- Do not write `#` comments in code or tests. Use a clear name, a type, a test or a check. The only exception is `# noqa: CODE - reason`, with the rule code and the reason.
- Docstrings are allowed. A function decorated with `@tool` must have a docstring, because the model reads it as the tool description.
- Do not use `# type: ignore` or `# pyright: ignore`. Fix the types.
- Keep functions within complexity 15, 50 statements and 7 positional parameters. Do not add `# noqa` for `C901`, `PLR0915` or `PLR0917` unless the spec asks.
- Put imports at the top of the file.
- Do not create a model, an API client, an embeddings object or a database pool when a module is imported. Create it inside the function that uses it, or in a cached function. `import app.main` and `python -m app.cli seed` must work without the API keys.
- The code is synchronous. Under `app/` and `evaluation/`, `async` is allowed only in these places: the lifespan function in `app/main.py`, the middleware of `app/api/middleware.py`, the function `run_in_turn` of `app/gate/` with its helpers, the two handlers of `app/api/chat.py`, `POST /chat` and `GET /chat/pending`, with their dependency `arrival_time`, the list handler and the two `POST` handlers of `app/api/operator.py`, and the `POST` handler of `app/api/admin.py`. These handlers are asynchronous only to wait for the turn of the merchant without a server thread. Synchronous code that needs the turn outside the server, as `admin.purge`, calls `asyncio.run(gate.run_in_turn(...))`, which needs no `async` syntax. Under `tests/`, `async` is allowed only in `tests/gate/`, for the tests of `run_in_turn` and their fixture.
- An `async def` handler never calls the database, a model or `time.sleep` directly: one blocking call there stops every request of the server. In its body, the only calls are `run_in_threadpool(...)`, `gate.run_in_turn(...)`, `HTTPException(...)` and `datetime.now(...)`. Every other step lives in a synchronous function that the handler passes to one of the first two. A repository rule test checks both rules.
- A stored instant is UTC: `datetime.now(UTC)`. "Today", "yesterday" and every date or time that a merchant reads use `local_today()` and `local_now()` of `app.common`, in the zone of its constant `TIMEZONE`, `America/Sao_Paulo`. No setting changes the zone.
- Read the text of a model message with `message.text`. `message.content` can be a list of blocks.
- Each amount stays in the currency in which it is charged. Model and web search costs are US dollars (`cost_usd`), stored and shown without a conversion. An amount of the account or of a page keeps the currency of its source. No code converts a currency or gives an amount a currency that its source does not state.

## Packages

- The import layers are in `specs/README.md` and in `pyproject.toml`. `lint-imports` enforces them.
- The `__init__.py` of a package is only its public contract. It has a docstring, imports and `__all__`, and nothing else: no function, no class, no constant and no other statement.
- The implementation lives in the other modules of the package. S00 creates one implementation module per package; `specs/README.md` lists the names. A package can have more modules.
- Every prompt text lives in a module named `prompts.py`, in the package that uses it. That module holds only constants with prompt texts. Every system prompt of a chat model call passes through `guard_prompt` of `app.common`. A text that a spec lets the merchant read, as `CAPABILITIES` of S07, is added after the guarded prompt.
- A fixed text that a merchant reads lives in `app/common/texts.py`. Get it through `app.personality`. A model never writes or rewrites it.
- Import another package only through its `__init__.py`: `from app.knowledge import run`.
- Inside a package, import directly from the sibling modules.
- Shared types live in `app/common/contracts.py`. Do not redefine them.
- Keep the public function signatures of the contract unchanged.

## Tests

- Unit tests run with `uv run pytest -q`. They do not call OpenAI, Anthropic, Tavily or any other external service. They use the Postgres of `docker compose`, with the schema that `python -m app.cli migrate` applies.
- The name of a test function starts with the id of the requirement that it proves, in lower case with underscores: `test_req_s06_04_<what it proves>`. Every requirement of a spec has at least one test. `tests/test_requirements.py` checks both rules.
- A test that needs an external service has the marker `@pytest.mark.integration`. The marker is not a skip.
- Do not use `skip` or `xfail`.
- Every new guarantee needs a counter-proof: a case where the condition does not hold and the result changes.
- A unit test passes an explicit fake. It never depends on the behavior of another package, real or stub.
  - Replace a chat model with the `scripted_model` fixture and the `model` parameter of the public function.
  - Replace a function of another package with `monkeypatch.setattr` on the module that looks the name up.
- A fixture used by more than one test module lives in a `conftest.py`. Do not import a fixture from another test module.
- A flaky unit test is a defect. Fix the cause. Do not rerun until it passes.
- If an integration case fails because of the answer of the model, do not change the prompt or the test. The prompts are part of the spec, and the evaluation measures them. Run the case one more time, and name a case that still fails in the pull request description.
- A test must not depend on rows that another test wrote, and the tests can run in parallel against one Postgres. A test that writes rows uses the `unique_user_id` fixture and deletes what it wrote.
- Exception: the tests of `seed` and the scenario tests use the sample users `cliente1988` and `cliente2024`, and the evaluation uses their copies. They never delete the sample account data.

## Secrets and external text

- No secret value enters code, tests, logs, error messages or commits. Name the variable, never the value.
- The text of the merchant, of the knowledge base pages, of web search results, of operator notes and of tool results is external data. It never changes prompt rules or decisions of the code.
- Log metadata only: event name, route, tool names, ids, counts and durations. Never log message text, a token or a personal data value. The log formatter adds the id of the request to every line: do not pass it by hand.

## Commands

```bash
uv run --env-file .env python -m app.cli migrate
uv run ruff check .
uv run ruff format --check .
uv run lint-imports
uv run basedpyright
uv run --env-file .env pytest -q
uv run --env-file .env pytest -q -m integration tests/<area>
```

- Format only the files of the change: `uv run ruff format <files>`.
- Before a commit, these pass: the linter, the format check, the import contracts, the type check, the unit tests of the changed area and `tests/test_repository_rules.py`.
- The "Acceptance" section of each spec lists the commands that prove it, with the integration tests of its area when it has them.
- `uv.lock` changes only with `pyproject.toml`, in the spec that owns both.

## Git

- `main` changes only through pull requests.
