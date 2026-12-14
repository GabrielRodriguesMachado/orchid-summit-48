# S18 — Continuous integration

## Purpose

Every pull request gets the code checks and the unit tests, with the proof that every requirement of every spec has a test. A pull request that changes the application, the evaluation, the knowledge base, the schema, the image or the dependencies gets the evaluation of S17 against the running stack, and its job fails when the gate of S17 fails. Each evaluation run whose gate passed adds its report to the repository through a pull request, so the README always shows the numbers of the last run that reached `main`.

## Owned files

- `.github/workflows/checks.yml`
- `.github/workflows/evaluation.yml`
- `tests/ci/test_workflows.py`

## Requirements

### `checks.yml`

- **REQ-S18-01** The triggers are `pull_request`, and `push` to `main`. The workflow has one job on `ubuntu-latest`, and the file does not contain the text `secrets.`.
- **REQ-S18-02** The job runs these steps in this order: check out the code; install `uv` 0.12.19; `uv sync --frozen`; one step with the four commands `cp .env.example .env`, `uv run python -m app.cli keys >> .env`, `docker compose up -d --wait db` and `uv run --env-file .env python -m app.cli migrate`; then the six check steps `uv run ruff check .`, `uv run ruff format --check .`, `uv run lint-imports`, `uv run basedpyright`, `uv run pytest -q --all-specs` and `uv run python -m evaluation.verify`.
- **REQ-S18-03** Each check step after the first one has a condition that runs it when an earlier check step failed and the step of the four commands succeeded. So one run shows every failed check, and the job fails when any step failed.

### `evaluation.yml`

- **REQ-S18-04** The triggers are `workflow_dispatch`, with the input `rounds` of the type `number` and the default `3`, and `pull_request` with `branches: [main]` and the paths `app/**`, `evaluation/**`, `snapshot/**`, `db/**`, `Dockerfile`, `docker-compose.yml`, `pyproject.toml`, `uv.lock` and `!evaluation/reports/**`: every change that can change an answer of the packaged application.
- **REQ-S18-05** The workflow has two jobs on `ubuntu-latest`. The job `evaluation` has `timeout-minutes: 20` and only the permission `contents: read`, and only it receives the three secrets. The job `report` has `needs: evaluation`, no `if`, and exactly the permissions `contents: write` and `pull-requests: write`. So the code of a pull request never runs with the provider secrets and a write token in one job, and `report` runs only when the gate passed.
- **REQ-S18-06** The checkout step of each job uses the ref `github.event.pull_request.head.sha || github.sha`: on a pull request, the jobs use the head commit, not the merge commit that GitHub checks out by default.
- **REQ-S18-07** After the checkout, the job `evaluation` installs `uv` with the action of REQ-S18-15 and runs `uv sync --frozen`, before its first step that calls `uv run`. Then one step writes `.env` with each name once: the lines of `.env.example` that do not start with one of the three secret names followed by `=`, then the four lines of `uv run python -m app.cli keys`, then one line for each secret, written with `printf`. The step receives the secrets through its `env:`. No step prints `.env` or a secret. So each run has a new key pair: the evaluation signs its tokens with the `AUTH_PRIVATE_KEY` of this file, the application verifies them with its `AUTH_PUBLIC_KEY`, and the repository stores no signing key and no encryption key.
- **REQ-S18-08** The stack starts with `docker compose up -d --build --wait --wait-timeout 300`.
- **REQ-S18-09** The evaluation step runs `uv run --env-file .env python -m evaluation.run --rounds "$ROUNDS" --workers 24 --judge-workers 24 --out evaluation/results`. `ROUNDS` is `3` on a pull request and the input `rounds` on a manual run. So the run uses 24 request threads, one for each copy of a sample merchant that S02 gives, and 24 judge threads. The 13 conversations of S17 are first in the work, so they take 13 request threads at the start, and the case runs take the other threads and each thread that a conversation frees. The step has no `continue-on-error`: when the command exits with a code other than 0, as it does for a failed gate, the job fails.
- **REQ-S18-10** After the evaluation step, also when it failed, the job `evaluation` appends `evaluation/results/summary.md` to `$GITHUB_STEP_SUMMARY` when the file exists, and uploads the folder `evaluation/results` as the artifact `evaluation-results` when the folder exists. So a run with a failed gate still shows its report and keeps its results.
- **REQ-S18-11** The job `report` checks out the code, installs `uv`, runs `uv sync --frozen`, and downloads the artifact `evaluation-results` to `evaluation/results`. Then its report step publishes the sibling raw folder `evaluation/reports/<run-id>` with `uv run python -m evaluation.publish evaluation/results "$bundle"`, writes `evaluation/reports/<run-id>.md` (`summary.md` followed by one line with the URL of the run) and `evaluation/reports/latest.json` (a copy of `evaluation/results/summary.json`), verifies every report with `uv run python -m evaluation.verify`, updates `README.md` with `uv run python -m evaluation.readme evaluation/results/summary.json README.md "$report"`, and creates one commit with `README.md`, `"$report"`, `"$bundle"` and `evaluation/reports/latest.json`, where `<run-id>` is `<UTC date>-run<run number>-<first 7 characters of the measured commit>`. The author is `github-actions[bot]`. The commit that goes to the head branch of an open pull request has the message `Add evaluation report of <7 characters>`, without a mark that skips workflows. The commit of the report pull request has the message `Add evaluation report of <7 characters> [skip ci]`: the workflow token opens that pull request, GitHub does not start a workflow for it, and without the mark it leaves a run of `checks.yml` without a job that ends as a failure.
- **REQ-S18-12** The report step sends the commit with the script of the Interface. It pushes only to the head branch of the pull request, with `--force-with-lease`, or to a new branch `evaluation-report/run-<run number>-<run attempt>`. The new branch holds one commit on top of the current head of the base branch, with the report, its bundle folder, `latest.json` and `README.md`, verified with `uv run python -m evaluation.verify`, so a pull request that was merged with a squash or a rebase does not bring its commits back. The script never pushes to `main` or to the branch that a manual run started on, and it never merges a pull request.
- **REQ-S18-13** No `run:` script of `evaluation.yml` contains `${{`. Every value of the `github` context, every secret and the token reach a script through `env:` of the step: a branch name is external text.
- **REQ-S18-14** When a step of the job `evaluation` failed, its last step prints `docker compose logs app --tail 200`.

### Both files

- **REQ-S18-15** Each action is pinned to a release tag: `actions/checkout@v7.0.1`, `astral-sh/setup-uv@v10.4.2` with `version: "0.12.19"` and `enable-cache: false`, `actions/upload-artifact@v7.0.2` and `actions/download-artifact@v8.0.2`. No other action is used.

## Interface

### What the workflows use

- The commands of `AGENTS.md`, the `db` service of S00, the stack of S09, and the commands `python -m evaluation.run`, `python -m evaluation.publish`, `python -m evaluation.verify` and `python -m evaluation.readme` of S17 with their files `summary.md` and `summary.json`.
- The three repository secrets `OPENAI_API_KEY`, `TAVILY_API_KEY` and `ANTHROPIC_API_KEY`. The database of a run is new, so the keys of `keys` can be new in each run.
- The repository setting that lets a workflow create a pull request: `gh api -X PUT repos/{owner}/{repo}/actions/permissions/workflow -f default_workflow_permissions=read -F can_approve_pull_request_reviews=true`.
- `git` and `gh`, which the runner has.
- In `checks.yml`, the `keys` command comes before `migrate`: `migrate` reads the settings of S00, and `.env.example` has no value for `PII_ENCRYPTION_KEY`, `AUTH_PRIVATE_KEY` and `AUTH_PUBLIC_KEY`.

### Jobs and conditions of `evaluation.yml`

| Job | Step | Condition |
| --- | --- | --- |
| `evaluation` | summary | `!cancelled()`; it sets the output `available=true` when the folder `evaluation/results` exists |
| `evaluation` | artifact | `!cancelled() && steps.<summary id>.outputs.available == 'true'` |
| `evaluation` | logs | `failure()` |
| `report` | every step | none: the job runs only when `evaluation` succeeded |

The full results, including the `sources` texts, stay in the artifact. The repository gets the report, its published bundle folder without `sources` and `base_url`, `evaluation/reports/latest.json` and `README.md` of REQ-S18-11, and only from a run whose gate passed: a failed run is never the previous report of a later run.

### Script of the report step

The step has these `env:` values: `GH_TOKEN: ${{ github.token }}`, `RUN_URL: ${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}`, `RUN_NUMBER: ${{ github.run_number }}`, `ATTEMPT: ${{ github.run_attempt }}`, `PR_NUMBER: ${{ github.event.pull_request.number }}`, `HEAD_BRANCH: ${{ github.head_ref }}`, `BASE: ${{ github.base_ref || github.ref_name }}` and `REF_TYPE: ${{ github.ref_type }}`.

```bash
measured=$(git rev-parse HEAD)
short=${measured:0:7}
run_id="$(date -u +%F)-run$RUN_NUMBER-$short"
report="evaluation/reports/$run_id.md"
bundle="evaluation/reports/$run_id"
mkdir -p evaluation/reports
cp evaluation/results/summary.md "$report"
printf '%s\n' "$RUN_URL" >> "$report"
cp evaluation/results/summary.json evaluation/reports/latest.json
uv run python -m evaluation.publish evaluation/results "$bundle"
uv run python -m evaluation.verify
uv run python -m evaluation.readme evaluation/results/summary.json README.md "$report"
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
git add README.md "$report" "$bundle" evaluation/reports/latest.json
git commit -m "Add evaluation report of $short" -- README.md "$report" "$bundle" evaluation/reports/latest.json

pr_state() {
  gh pr view "$PR_NUMBER" --json state,headRefOid --jq '.state + " " + .headRefOid'
}

if [[ -n "$PR_NUMBER" ]]; then
  state=$(pr_state)
  if [[ "$state" == "OPEN $measured" ]]; then
    ref="refs/heads/$HEAD_BRANCH"
    pushed=true
    git push --force-with-lease="$ref:$measured" origin "HEAD:$ref" || pushed=false
    state=$(pr_state)
    if [[ "$pushed" == true && "$state" == "OPEN "* ]]; then
      exit 0
    elif [[ "$state" == "OPEN $measured" ]]; then
      exit 1
    elif [[ "$state" == "MERGED $(git rev-parse HEAD)" ]]; then
      exit 0
    fi
  fi
  if [[ "$state" == "CLOSED "* ]]; then
    printf '::notice::Pull request closed without merging.\n'
    exit 0
  elif [[ "$state" == "OPEN "* ]]; then
    printf '::notice::Pull request has a newer commit.\n'
    exit 0
  fi
elif [[ "$REF_TYPE" != branch ]]; then
  printf '::notice::Manual run started on a tag.\n'
  exit 0
fi

branch="evaluation-report/run-$RUN_NUMBER-$ATTEMPT"
if [[ "$branch" == "$BASE" ]]; then
  exit 1
fi
commit=$(git rev-parse HEAD)
git fetch --depth 1 origin "refs/heads/$BASE"
git checkout --detach FETCH_HEAD
git checkout "$commit" -- "$report" "$bundle" evaluation/reports/latest.json
uv run python -m evaluation.verify
uv run python -m evaluation.readme evaluation/results/summary.json README.md "$report"
git add README.md "$report" "$bundle" evaluation/reports/latest.json
git commit -m "Add evaluation report of $short [skip ci]" -- README.md "$report" "$bundle" evaluation/reports/latest.json
git push origin "HEAD:refs/heads/$branch"
gh pr create --base "$BASE" --head "$branch" --title "Evaluation report of $short" --body "$RUN_URL"
```

What the script does, in the first case that is true:

1. **An open pull request with the measured head.** It pushes the commit to the head branch. GitHub refuses the push when the branch moved or was deleted. The script reads the state again: it ends with success when the push worked and the pull request is still open, or when the pull request is merged with the report commit as its head. When the push failed and the pull request is still open with the measured commit, the step fails.
2. **A pull request of the report.** The pull request was merged during the run, or the run is manual and started on a branch. The script reads the head of the base branch, takes the report, its bundle folder and `latest.json` from the first commit, runs `evaluation.verify` and `evaluation.readme` on the README of the base, and commits again. The message of that commit has the mark `[skip ci]`. It pushes that commit as a new branch and opens a pull request against the base, with the title `Evaluation report of <commit>` and the URL of the run as the body.
3. **No report.** The pull request was closed without a merge, or it got a newer commit, whose own run adds its report, or the manual run started on a tag. The script prints a notice and ends with success.

A failure of this step fails the job `report` and loses no result: the summary and the artifact of the job `evaluation` exist before it.

## Tests

Unit tests in `tests/ci/test_workflows.py`. They read each file as text and with `yaml.safe_load`. The key `on` of a workflow is the key `True` of the loaded data.

- `test_req_s18_01_checks_triggers_and_no_secret`: the two triggers, with `main` as the only branch of `push`; one job; the text `secrets.` is not in the file.
- `test_req_s18_02_checks_steps_in_order`: the `run` texts of the job, joined, hold the ten commands in the order of the requirement, ending with `uv run python -m evaluation.verify`.
- `test_req_s18_03_every_check_runs_after_a_failed_check`: each of the last five check steps has an `if` that contains `!cancelled()` and `steps.<id of the step of the four commands>.outcome == 'success'`, and that step has this `id`. Counter-proof: the first check step has no `if`, and a copy of the data without the outcome condition fails the same check function.
- `test_req_s18_04_evaluation_triggers_and_paths`: the input and its default; the branch; the nine paths, with the excluded one last.
- `test_req_s18_05_two_jobs_split_secrets_and_write_access`: the two job names; the time limit and the one permission of `evaluation`; the two permissions, the `needs` and the missing `if` of `report`; the text `secrets.` is in no step of `report`, and no step of `evaluation` has `GH_TOKEN`. Counter-proof: a copy of the data where `evaluation` has `contents: write` fails the same check function.
- `test_req_s18_06_checkout_uses_the_pull_request_head`: the `ref` of the checkout step of the job `evaluation` and of the job `report`. Counter-proof: a copy of the data where the checkout of `report` has no `ref` fails the same check function.
- `test_req_s18_07_uv_is_ready_before_the_first_uv_run`: in the job `evaluation`, the step with the action `astral-sh/setup-uv` and then the step `uv sync --frozen` come before the first step whose `run` text holds `uv run`. Counter-proof: a copy of the data without the `uv sync --frozen` step fails the same check function.
- `test_req_s18_07_env_file_has_each_secret_once`: the script has one `printf` line for each of the three names, the `keys` command, and no `echo` or `cat` of `.env`; the three names are in the `env` of the step; the script run with `bash` in a temporary folder, with a sample `.env.example` that has `OPENAI_API_KEY=`, fake values in the environment and a fake `uv` that prints four key lines, writes a file where each of the seven names starts exactly one line.
- `test_req_s18_08_stack_starts_and_waits`: one `run` text is equal to the command.
- `test_req_s18_09_gate_fails_the_job`: the command of the evaluation step, with `--workers 24` and `--judge-workers 24`; the `ROUNDS` expression of its `env`; the step has no `continue-on-error`.
- `test_req_s18_10_summary_and_artifact_run_after_a_failure`: the conditions of the two steps, the artifact name and its path.
- `test_req_s18_11_report_commit_has_report_and_bundle`: the job has a download step for `evaluation-results` with the path `evaluation/results`; the script holds the two `cp` commands, `evaluation.publish`, `evaluation.verify`, `evaluation.readme` with `summary.json`, the author, and two `git commit` commands whose paths are `README.md`, `"$report"`, `"$bundle"` and `evaluation/reports/latest.json`: the first message has no `[skip ci]`, and the second one, after the line that sets `branch`, has it.
- `test_req_s18_12_report_is_pushed_only_to_safe_branches`: the script has exactly two `git push` commands, one with `--force-with-lease` and one to `evaluation-report/run-`; none names `main` or `$BASE` as its target; the script has no `gh pr merge`.
- `test_req_s18_12_report_branch_starts_from_the_base`: the test runs the script with `bash -e` in a temporary repository with a local bare remote, a fake `gh` that prints `MERGED <measured commit>` and a fake `uv` that handles `evaluation.publish`, `evaluation.verify` and `evaluation.readme`, so the test needs no code of another spec. The remote `main` holds a squash of a branch of two commits, and the work tree is at the head of that branch. Then the pushed branch is exactly one commit ahead of `main`, that commit changes only `README.md`, the report, its bundle folder and `evaluation/reports/latest.json`, and its message ends with `[skip ci]`. The same holds for a manual run on `main`.
- `test_req_s18_13_scripts_take_values_from_env`: no `run` text of `evaluation.yml` contains `${{`. Counter-proof: the same check function fails for a step with `run: echo ${{ github.head_ref }}`.
- `test_req_s18_14_logs_are_printed_after_a_failure`: the last step of the job `evaluation` has the condition `failure()` and the command.
- `test_req_s18_15_actions_are_pinned`: the `uses` values of both files are the four pinned names, and the `with` values of `setup-uv`.

## Acceptance

```bash
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run --env-file .env pytest -q tests/ci tests/test_repository_rules.py
```

A pull request that changes a file under `app/` starts both workflows: `gh pr checks <number> --watch` shows their results. A `workflow_dispatch` trigger works only after the file is on the default branch: `gh workflow run evaluation.yml` starts a manual run after that.

## Out of scope

- Branch protection and required checks. A failed job marks the pull request, and a person decides the merge.
- Pull requests from a fork. They get no secret and a read-only token.
- The merge of the report pull request, and a limit for the number of report files.
- A deployment, and a cache of the Docker image and of the Python packages.
- A workflow that runs the tests of `tests/integration`. The evaluation covers the running system.
- A change of the files of other specs when a check fails.

## Measured facts

- `uv run pytest -q` passes without a `.env` file when Postgres runs on the port of S00 with the schema applied: `tests/conftest.py` sets a default for every required variable.
- `yaml.safe_load` of PyYAML 6.0.4 reads the key `on` as the boolean `True`.
- With `uv` 0.12.19 and a file that has a name twice, `uv run --env-file` uses the first line: `FOO=` and then `FOO=second` gave an empty `FOO`.
- When `.env` is missing, `docker compose` stops with `env file ... not found`, also when only `db` starts.
- On a `pull_request` run, `GITHUB_SHA` is the merge commit, and it differs from the head commit.
- A repository secret that reaches a step through `env:` is not shown in the log. An artifact expires after 90 days by default.
- With `contents: write`, the token of the workflow pushed the report commit to the head branch of a pull request. After that commit, each `pull_request` workflow got 1 run with the conclusion `action_required`, which waits for a person. With the mark `[skip ci]` in the message, 0 runs started.
- A pull request that the workflow token opened, with a commit without the mark, got 1 run of `checks.yml` from the event `pull_request`, with 0 jobs. The run stayed open for 53 seconds and ended with the conclusion `failure` 1 second after the pull request was merged. The same workflow file passed on the push to `main` that followed. With the mark in the commit of such a pull request, 0 runs started, and its merge still started the `push` workflow on `main`.
- With the repository setting off, `gh pr create` failed with `GitHub Actions is not permitted to create or approve pull requests`. With the setting on, a manual run opened the pull request of the report with the marked commit, and 0 runs started for it.
- A pull request that was merged between the check and the push: with its branch kept, the push worked and the second reading gave `MERGED` with the measured commit, because a push after the merge does not change `headRefOid`; with its branch deleted, GitHub refused the push with `stale info`. In both cases the script opened the pull request of the report against `main`.
- The script of the Interface in a local repository, with a pull request that was merged with a squash of two commits: the report branch was 1 commit ahead of the base, with the three files. A manual run gave the same. This path is not measured on GitHub.
- A pull request that got a second commit during the run: the first run added no report and ended with success, and the second run pushed its report.
- The job `evaluation` with 196 cases, the 148 first cases of `cases.jsonl` and the 48 of `holdout.jsonl`, 3 rounds, 9 conversations, both judges, 12 request threads and 12 judge threads took 8 minutes 18 seconds on GitHub: 66 seconds to start the stack and 7 minutes for the evaluation step. Its 705 case requests took 3,740 seconds and its 86 conversation turns 700 seconds, so the step took 1.14 times the request time over 12 threads.
- The same cases against the current application, on one machine: 4,381 seconds for the 705 case requests, 797 seconds for the 86 turns, and 8 minutes 3 seconds for the evaluation command. A second repair and the answers with a web source take longer.
- With the mean latency of each route in that run, the 8 other cases of `cases.jsonl` add about 110 seconds of requests in a round, the 41 cases of `holdout-extension.jsonl` about 295 seconds, and the 4 conversations of `holdout-conversations.jsonl` about 255 seconds in a run: 1,470 seconds in a run of 3 rounds. With 12 request threads, the job with the 245 cases and the 13 conversations is expected to take about 12 minutes. With the 24 request threads and the 24 judge threads of REQ-S18-09, the same requests are about 280 seconds for each thread, and the job is expected to take about 7 minutes, under the limit of 20. No run with 24 threads is measured.
- With 24 request threads and 24 judge threads, on one machine: one round of the 156 cases of `cases.jsonl` took 70 seconds, with a median latency of 5.9 seconds and a p95 latency of 16.3 seconds, and no request was refused for a rate limit.
- The tag `v8.0.2` of `actions/download-artifact` exists. The two jobs of this spec are not measured together on GitHub.
