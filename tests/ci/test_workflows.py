import os
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(".github/workflows")
CHECKS_TEXT = (WORKFLOWS / "checks.yml").read_text()
CHECKS = yaml.safe_load(CHECKS_TEXT)
EVALUATION = yaml.safe_load((WORKFLOWS / "evaluation.yml").read_text())
JOBS = EVALUATION["jobs"]
CHECK_STEPS = CHECKS["jobs"]["checks"]["steps"]
EVAL_STEPS = JOBS["evaluation"]["steps"]
REPORT_STEPS = JOBS["report"]["steps"]
SCRIPT = REPORT_STEPS[-1]["run"]
CHECKOUT = "actions/checkout@v7.0.1"
SETUP = "astral-sh/setup-uv@v10.4.2"
UPLOAD = "actions/upload-artifact@v7.0.2"
DOWNLOAD = "actions/download-artifact@v8.0.2"
ARTIFACT = {"name": "evaluation-results", "path": "evaluation/results"}


def test_req_s18_01_checks_triggers_and_no_secret():
    assert CHECKS[True] == {"pull_request": None, "push": {"branches": ["main"]}}
    assert list(CHECKS["jobs"]) == ["checks"]
    assert CHECKS["jobs"]["checks"]["runs-on"] == "ubuntu-latest"
    assert "secrets." not in CHECKS_TEXT


def test_req_s18_02_checks_steps_in_order():
    assert [step["uses"] for step in CHECK_STEPS[:2]] == [CHECKOUT, SETUP]
    assert [step["run"].strip() for step in CHECK_STEPS[2:]] == [
        "uv sync --frozen",
        "cp .env.example .env\nuv run python -m app.cli keys >> .env\n"
        "docker compose up -d --wait db\nuv run --env-file .env python -m app.cli migrate",
        "uv run ruff check .",
        "uv run ruff format --check .",
        "uv run lint-imports",
        "uv run basedpyright",
        "uv run pytest -q --all-specs",
        "uv run python -m evaluation.verify",
    ]


def test_req_s18_03_every_check_runs_after_a_failed_check():
    def check(steps):
        assert "if" not in steps[4]
        assert all("continue-on-error" not in step for step in steps)
        for step in steps[5:]:
            assert step["if"] == "${{ !cancelled() && steps." + steps[3]["id"] + ".outcome == 'success' }}"

    check(CHECK_STEPS)
    broken = deepcopy(CHECK_STEPS)
    broken[-1]["if"] = "${{ !cancelled() }}"
    with pytest.raises(AssertionError):
        check(broken)


def test_req_s18_04_evaluation_triggers_and_paths():
    assert EVALUATION[True] == {
        "workflow_dispatch": {"inputs": {"rounds": {"type": "number", "default": 3}}},
        "pull_request": {
            "branches": ["main"],
            "paths": [
                "app/**",
                "evaluation/**",
                "snapshot/**",
                "db/**",
                "Dockerfile",
                "docker-compose.yml",
                "pyproject.toml",
                "uv.lock",
                "!evaluation/reports/**",
            ],
        },
    }


def test_req_s18_05_two_jobs_split_secrets_and_write_access():
    def check(jobs):
        assert set(jobs) == {"evaluation", "report"}
        assert all(job["runs-on"] == "ubuntu-latest" for job in jobs.values())
        evaluation, report = jobs["evaluation"], jobs["report"]
        assert evaluation["timeout-minutes"] == 20
        assert evaluation["permissions"] == {"contents": "read"}
        assert "GH_TOKEN" not in str(evaluation)
        assert report["permissions"] == {"contents": "write", "pull-requests": "write"}
        assert report["needs"] == "evaluation"
        assert "if" not in report and all("if" not in step for step in report["steps"])
        assert "secrets." not in str(report)

    check(JOBS)
    broken = deepcopy(JOBS)
    broken["evaluation"]["permissions"]["contents"] = "write"
    with pytest.raises(AssertionError):
        check(broken)


def test_req_s18_06_checkout_uses_the_pull_request_head():
    def check(jobs):
        for job in jobs.values():
            checkout = job["steps"][0]
            assert checkout["uses"] == CHECKOUT
            assert checkout["with"].get("ref") == "${{ github.event.pull_request.head.sha || github.sha }}"

    check(JOBS)
    broken = deepcopy(JOBS)
    del broken["report"]["steps"][0]["with"]["ref"]
    with pytest.raises(AssertionError):
        check(broken)


def test_req_s18_07_uv_is_ready_before_the_first_uv_run():
    def check(steps):
        assert steps[1]["uses"] == SETUP
        assert steps[2].get("run") == "uv sync --frozen"
        assert all("uv run" not in step.get("run", "") for step in steps[:3])

    check(EVAL_STEPS)
    with pytest.raises(AssertionError):
        check(EVAL_STEPS[:2] + EVAL_STEPS[3:])


def test_req_s18_07_env_file_has_each_secret_once(tmp_path):
    step = EVAL_STEPS[3]
    script = step["run"]
    secrets = {name: f"fake-{name}" for name in ("OPENAI_API_KEY", "TAVILY_API_KEY", "ANTHROPIC_API_KEY")}
    assert step["env"] == {name: "${{ secrets." + name + " }}" for name in secrets}
    for name in secrets:
        assert script.count(f"printf '{name}=") == 1
    assert "uv run python -m app.cli keys" in script
    assert "echo" not in script and "cat " not in script
    keys = ["PII_ENCRYPTION_KEY", "AUTH_PRIVATE_KEY", "AUTH_PUBLIC_KEY", "METRICS_TOKEN"]
    (tmp_path / ".env.example").write_text("DATABASE_URL=test\n" + "".join(f"{name}=\n" for name in secrets))
    fake = "uv() { printf '%s=fake\\n' " + " ".join(keys) + "; }\n"
    result = subprocess.run(
        ["bash", "-e", "-c", fake + script],
        cwd=tmp_path,
        env={**os.environ, **secrets},
        capture_output=True,
        check=True,
    )
    assert not result.stdout and not result.stderr
    assert (tmp_path / ".env").read_text().splitlines() == [
        "DATABASE_URL=test",
        *(f"{key}=fake" for key in keys),
        *(f"{k}={v}" for k, v in secrets.items()),
    ]


def test_req_s18_08_stack_starts_and_waits():
    assert EVAL_STEPS[4]["run"] == "docker compose up -d --build --wait --wait-timeout 300"


def test_req_s18_09_gate_fails_the_job():
    step = EVAL_STEPS[5]
    assert step["run"] == (
        'uv run --env-file .env python -m evaluation.run --rounds "$ROUNDS" '
        "--workers 24 --judge-workers 24 --out evaluation/results"
    )
    assert step["env"]["ROUNDS"] == "${{ github.event_name == 'pull_request' && 3 || inputs.rounds }}"
    assert "continue-on-error" not in step


def test_req_s18_10_summary_and_artifact_run_after_a_failure():
    summary, artifact = EVAL_STEPS[6:8]
    assert summary["if"] == "${{ !cancelled() }}"
    assert "if [[ -d evaluation/results ]]" in summary["run"]
    assert 'echo "available=true" >> "$GITHUB_OUTPUT"' in summary["run"]
    assert "if [[ -f evaluation/results/summary.md ]]" in summary["run"]
    assert 'cat evaluation/results/summary.md >> "$GITHUB_STEP_SUMMARY"' in summary["run"]
    assert artifact["if"] == "${{ !cancelled() && steps." + summary["id"] + ".outputs.available == 'true' }}"
    assert artifact["uses"] == UPLOAD
    assert artifact["with"] == ARTIFACT


def test_req_s18_11_report_commit_has_report_and_bundle():
    assert REPORT_STEPS[1]["uses"] == SETUP
    assert REPORT_STEPS[2]["run"] == "uv sync --frozen"
    assert REPORT_STEPS[3] == {"uses": DOWNLOAD, "with": ARTIFACT}
    assert 'cp evaluation/results/summary.md "$report"' in SCRIPT
    assert 'printf \'%s\\n\' "$RUN_URL" >> "$report"' in SCRIPT
    assert "cp evaluation/results/summary.json evaluation/reports/latest.json" in SCRIPT
    assert 'uv run python -m evaluation.publish evaluation/results "$bundle"' in SCRIPT
    assert SCRIPT.count("uv run python -m evaluation.verify") == 2
    assert SCRIPT.count('uv run python -m evaluation.readme evaluation/results/summary.json README.md "$report"') == 2
    assert "git config user.name 'github-actions[bot]'" in SCRIPT
    paths = 'README.md "$report" "$bundle" evaluation/reports/latest.json'
    before, after = SCRIPT.split('branch="evaluation-report/run-$RUN_NUMBER-$ATTEMPT"')
    for part, mark in [(before, ""), (after, " [skip ci]")]:
        assert [line for line in part.splitlines() if line.startswith("git commit")] == [
            f'git commit -m "Add evaluation report of $short{mark}" -- {paths}'
        ]


def test_req_s18_12_report_is_pushed_only_to_safe_branches():
    assert 'ref="refs/heads/$HEAD_BRANCH"' in SCRIPT
    assert 'branch="evaluation-report/run-$RUN_NUMBER-$ATTEMPT"' in SCRIPT
    assert 'if [[ "$branch" == "$BASE" ]]' in SCRIPT
    assert [line.strip() for line in SCRIPT.splitlines() if "git push" in line] == [
        'git push --force-with-lease="$ref:$measured" origin "HEAD:$ref" || pushed=false',
        'git push origin "HEAD:refs/heads/$branch"',
    ]
    assert "gh pr merge" not in SCRIPT


@pytest.mark.parametrize("manual", [False, True])
def test_req_s18_12_report_branch_starts_from_the_base(tmp_path, manual):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "--bare", "remote.git")
    git("init", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.com")
    git("remote", "add", "origin", str(tmp_path / "remote.git"))
    (tmp_path / "README.md").write_text("base\n")
    git("add", "README.md")
    git("commit", "-m", "Initial")
    git("checkout", "-b", "feature")
    for name in ("first", "second"):
        (tmp_path / name).touch()
        git("add", name)
        git("commit", "-m", name)
    git("checkout", "main")
    git("merge", "--squash", "feature")
    git("commit", "-m", "Squash")
    git("push", "origin", "main")
    if not manual:
        git("checkout", "--detach", "feature")
    measured = git("rev-parse", "HEAD")
    results = tmp_path / "evaluation/results"
    results.mkdir(parents=True)
    (results / "summary.md").write_text("summary\n")
    (results / "summary.json").write_text("{}")
    fakes = """
gh() {
  case "$2" in
    view) echo "MERGED $MEASURED" ;;
    create) [[ "$4" == main && "$6" == evaluation-report/run-42-1 ]] ;;
    *) return 1 ;;
  esac
}
uv() {
  case "$4" in
    evaluation.publish) mkdir "$6" && cp "$5/summary.json" "$6/raw.json" ;;
    evaluation.verify) test -f evaluation/reports/latest.json ;;
    evaluation.readme) echo "$7" >> "$6" ;;
    *) return 1 ;;
  esac
}
"""
    env = dict(
        os.environ,
        MEASURED=measured,
        PR_NUMBER="" if manual else "1",
        REF_TYPE="branch",
        BASE="main",
        RUN_NUMBER="42",
        ATTEMPT="1",
        RUN_URL="https://example.org/run",
    )
    subprocess.run(["bash", "-e", "-c", fakes + SCRIPT], cwd=tmp_path, env=env, check=True)
    branch = "origin/evaluation-report/run-42-1"
    assert git("rev-parse", branch + "^") == git("rev-parse", "origin/main")
    assert git("log", "-1", "--format=%s", branch) == f"Add evaluation report of {measured[:7]} [skip ci]"
    report = git("show", branch + ":README.md").splitlines()[-1]
    assert report.endswith(f"-run42-{measured[:7]}.md")
    assert git("show", branch + ":" + report) == "summary\nhttps://example.org/run"
    assert set(git("diff", "--name-only", "origin/main", branch).splitlines()) == {
        "README.md",
        report,
        report.removesuffix(".md") + "/raw.json",
        "evaluation/reports/latest.json",
    }


def test_req_s18_13_scripts_take_values_from_env():
    def check(steps):
        assert all("${{" not in step.get("run", "") for step in steps)

    check(EVAL_STEPS + REPORT_STEPS)
    with pytest.raises(AssertionError):
        check([{"run": "echo ${{ github.head_ref }}"}])


def test_req_s18_14_logs_are_printed_after_a_failure():
    assert EVAL_STEPS[-1] == {"if": "failure()", "run": "docker compose logs app --tail 200"}


def test_req_s18_15_actions_are_pinned():
    steps = CHECK_STEPS + EVAL_STEPS + REPORT_STEPS
    assert {step["uses"] for step in steps if "uses" in step} == {CHECKOUT, SETUP, UPLOAD, DOWNLOAD}
    for step in steps:
        if step.get("uses") == SETUP:
            assert step["with"] == {"version": "0.12.19", "enable-cache": False}
