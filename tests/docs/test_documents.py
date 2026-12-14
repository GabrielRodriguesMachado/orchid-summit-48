import json
import re
from pathlib import Path

import pytest

from tests.integration.checks import MESSAGES

SECTIONS = [
    "Overview",
    "Quick start",
    "Demo: the ten scenarios",
    "API",
    "Architecture and message flow",
    "RAG pipeline",
    "Agent tools",
    "Design decisions",
    "Evaluation results",
    "Testing strategy",
    "Development method and LLM tools",
    "Known limits",
    "Documentation",
]
DOCUMENTS = {
    "architecture.md": [
        "Request path",
        "Router and plan",
        "Agents and tools",
        "Personality and fixed texts",
        "Verification and supervisor",
        "Graph",
        "Action with confirmation",
        "Human handoff",
        "Knowledge base search",
        "Conversations and history",
        "Packages and layers",
    ],
    "evaluation.md": [
        "Case sets",
        "Long conversations",
        "Attack categories",
        "Checks by code",
        "Judges",
        "Retrieval",
        "Targets and gate",
        "How to run",
        "Reports",
    ],
    "operations.md": [
        "Start and stop",
        "Settings",
        "Capacity and scaling",
        "Service level objectives",
        "Alerts",
        "Dashboards",
        "Traces",
        "Runbook",
        "Data retention",
        "Migrations",
    ],
    "security.md": [
        "Threats and controls",
        "Authentication and roles",
        "Personal data",
        "Guardrails and injected text",
        "Audit log",
        "Erasure and retention",
        "Secrets",
        "Known limits",
    ],
}
DECISIONS = [
    "001-router-returns-a-plan.md",
    "002-code-joins-the-drafts.md",
    "003-personality-owns-every-text.md",
    "004-checks-before-the-supervisor.md",
    "005-action-with-confirmation.md",
    "006-handoff-as-a-ticket.md",
    "007-postgres-for-turn-rate-and-idempotency.md",
    "008-hybrid-search-with-structure-chunks.md",
    "009-brasilia-time-and-totals-in-code.md",
    "010-holdout-two-judges-and-a-gate.md",
    "011-traces-without-message-text.md",
    "012-supervisor-replans-the-route.md",
]
COMMANDS = [
    "[ -f .env ] || cp .env.example .env",
    'docker compose run --rm --no-deps app python -m app.cli keys | while IFS= read -r line; do grep -q "^${line%%=*}=" .env || printf \'%s\\n\' "$line" >> .env; done',
    "docker compose up --build --wait",
    "TOKEN=$(docker compose run --rm --no-deps -e AUTH_PRIVATE_KEY app python -m app.cli token --role merchant --subject cliente1988)",
]
ANSWER = {
    "response": "A credit transaction for R$ 89.90 was declined on December 14 at 02:57 Brasília time. The error code was ADQ 4-91.\n\nADQ 4-91 is an error approving the sale. To resolve it:\n\n1. Press the Function key.\n2. Enter 38.\n3. Wait for the screen to turn green.\n4. Select Initialization.\n5. Wait for the screen to turn green again.\n6. Make a test sale.",
    "agents": ["support", "knowledge"],
    "sources": ["https://site.getnet.com.br/get-ajuda-erros-maquininha/erro-adq-4-91/"],
    "ticket_id": None,
    "request_id": "86b30664-f470-4165-9081-7d771b5af9de",
    "attended_by": "agent",
}
MONITOR = "docker compose -f docker-compose.yml -f ops/compose.monitoring.yml up -d"
KNOWLEDGE = "Knowledge searches the snapshot for Getnet questions. It gets the Tavily web search only on the route general, which the Router gives for general information and the supervisor can give once in a replan. After Support, it receives the findings."
ALERTS = [
    "ChatLatencyP95High",
    "ChatErrorRateHigh",
    "SupervisorFailuresHigh",
    "UnconfirmedRateHigh",
    "OpenTicketWaiting",
    "RouterFallbackHigh",
]
README = Path("README.md")
DOCS = Path("docs")
RECORDS = [f"docs/decisions/{DECISIONS[i - 1]}" for i in (1, 4, 5, 6, 10, 12)]
CONTRACT = "specs/S00-contracts-and-skeleton.md"
SEARCH = "specs/S03-rag.md"
ROUTER = "specs/S06-router.md"
METHOD_LINKS = {CONTRACT, SEARCH, ROUTER, "docs/evaluation.md", "docs/decisions/"}
START = "<!-- evaluation-results:start -->"
END = "<!-- evaluation-results:end -->"


def sections(text, expected, level="##"):
    parts = re.split(rf"^{level} (.+)$", text, flags=re.M)
    assert parts[1::2] == expected
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def readme():
    return sections(README.read_text(), SECTIONS)


def test_req_s10_14_readme_sections_and_length():
    text = README.read_text()
    content = sections(text, SECTIONS)
    outside = text.partition(START)[0] + text.partition(END)[2]
    assert len(outside.splitlines()) <= 350
    [diagram] = re.findall(r"```mermaid\n(.*?)```", content["Overview"], re.S)
    nodes = set(re.findall(r"(?:^\s*|-->\s*)(\w+)", diagram.partition("\n")[2], re.M))
    assert len(nodes) <= 6
    assert {"Message", "Router", "Knowledge", "Support", "Answer"} <= nodes
    assert "```mermaid" in content["Architecture and message flow"]
    swapped = "\n".join(f"## {title}" for title in [SECTIONS[1], SECTIONS[0], *SECTIONS[2:]])
    with pytest.raises(AssertionError):
        sections(swapped, SECTIONS)


def check_quick_start(text):
    lines = text.splitlines()
    positions = [lines.index(command) for command in COMMANDS]
    assert positions == sorted(positions)
    [curl] = [line for line in lines if line.startswith("curl ")]
    assert "Authorization: Bearer $TOKEN" in curl and MESSAGES[7] in curl and "POST" in curl and "/chat" in curl
    [block] = re.findall(r"```json\n(.*?)```", text, re.S)
    assert json.loads(block) == ANSWER
    assert "This is a recorded answer: the date, the time and the request_id differ in each run." in text
    assert MONITOR in lines


def test_req_s10_15_quick_start_commands():
    text = readme()["Quick start"]
    check_quick_start(text)
    [block] = re.findall(r"```json\n(.*?)```", text, re.S)
    for field, value in (("response", ANSWER["response"][:-1]), ("request_id", "00000000-0000-0000-0000-000000000000")):
        changed = json.dumps(ANSWER | {field: value})
        with pytest.raises(AssertionError):
            check_quick_start(text.replace(block, changed + "\n"))


def test_req_s10_16_demo_has_the_ten_messages():
    demo = readme()["Demo: the ten scenarios"]
    for message in MESSAGES:
        assert message in demo


def test_req_s10_17_results_block_markers():
    lines = readme()["Evaluation results"].splitlines()
    assert lines.count(START) == lines.count(END) == 1
    assert lines.index(START) < lines.index(END)


def links(text):
    return set(re.findall(r"\]\(([^)]+)\)", text))


def check_links(path, text):
    for target in links(text):
        if "://" in target:
            continue
        name, _, anchor = target.partition("#")
        if name:
            assert (path.parent / name).exists(), target
        if anchor:
            source = (path.parent / name).read_text() if name else text
            headings = re.findall(r"^#+ (.+)$", source, re.M)
            assert anchor in {re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-") for h in headings}


def test_req_s10_18_relative_links_resolve():
    required = {f"docs/{name}" for name in DOCUMENTS} | {"specs/README.md", *RECORDS} | METHOD_LINKS
    assert required <= links(README.read_text())
    for path in [README, *DOCS.rglob("*.md")]:
        check_links(path, path.read_text())
    check_links(README, "## Evaluation results\n[results](#evaluation-results)")
    for target in ("docs/missing.md", "#missing-section"):
        with pytest.raises(AssertionError):
            check_links(README, f"[invalid]({target})")


def test_req_s10_19_docs_headings():
    for name, headings in DOCUMENTS.items():
        parts = sections((DOCS / name).read_text(), headings)
        if name == "architecture.md":
            assert KNOWLEDGE in parts["Agents and tools"]
            for term in ("briefing", "human_service", "service_end", "protocol check"):
                assert term in parts["Human handoff"]


def test_req_s10_20_decision_files():
    folder = DOCS / "decisions"
    assert sorted(p.name for p in folder.iterdir()) == DECISIONS
    for name in DECISIONS:
        sections((folder / name).read_text(), ["Context", "Options", "Measurement", "Decision"])
    assert "PostgresSaver" in (folder / DECISIONS[5]).read_text()


def test_req_s10_21_operations_names_the_alerts():
    parts = sections((DOCS / "operations.md").read_text(), DOCUMENTS["operations.md"])
    sections(parts["Runbook"], ALERTS, "###")
    for name, threshold in zip(ALERTS, ["25 seconds", "5%", "5%", "10%", "3600 seconds", "5%"], strict=True):
        [line] = [line for line in parts["Alerts"].splitlines() if name in line]
        assert threshold in line
        assert line.endswith("5 minutes |" if name == "OpenTicketWaiting" else "10 minutes |")
    assert MONITOR in parts["Start and stop"]
    for term in (
        "http://127.0.0.1:16686",
        "getnet-support-agents",
        "`request`",
        "`node <name>`",
        "`chat_model`",
        "`tool <name>`",
        "route template",
    ):
        assert term in parts["Traces"]


def check_names(text, contract):
    for span in re.findall(r"`([^`\n]+)`", text):
        if span.startswith(("GET ", "POST ")):
            assert f"`{span}`" in contract
        elif "_" in span and re.fullmatch("[A-Z0-9_]+", span):
            assert span in {"APP_URL", "GF_AUTH_ANONYMOUS_ENABLED", "GF_AUTH_ANONYMOUS_ORG_ROLE"} or re.search(
                rf"\b{span}\b", contract
            )


def test_req_s10_22_named_routes_and_settings_exist():
    contract = Path(CONTRACT).read_text()
    for path in [README, *DOCS.rglob("*.md")]:
        check_names(path.read_text(), contract)
    for span in ("GET /missing", "MISSING_SETTING"):
        with pytest.raises(AssertionError):
            check_names(f"`{span}`", contract)


def items(section):
    return [line for line in section.splitlines() if line.startswith("- ")]


def check_coverage(text):
    parts = sections(text, SECTIONS)
    rag = sections(parts["RAG pipeline"], ["Ingestion", "Storage", "Retrieval", "Generation"], "###")
    for term in ("154", "388", "1,200"):
        assert term in rag["Ingestion"]
    for term in ("1536", "Portuguese", "English"):
        assert term in rag["Storage"]
    for tool in (
        "search_knowledge_base",
        "search_web",
        "get_receivables_schedule",
        "get_recent_transactions",
        "get_terminal_status",
        "get_support_tickets",
        "get_service_requests",
        "propose_technical_visit",
    ):
        assert tool in parts["Agent tools"]
    for item, path in zip(items(parts["Design decisions"]), RECORDS, strict=True):
        assert path in links(item)
    assert len(items(parts["Testing strategy"])) == 7
    assert len(items(parts["Known limits"])) == 5


def test_req_s10_23_readme_covers_the_required_items():
    text = README.read_text()
    check_coverage(text)
    with pytest.raises(AssertionError):
        check_coverage(text.replace("### Storage", ""))


def check_method(text, counts):
    labels = [
        "Specs first",
        "Requirement to test",
        "Measured decisions",
        "Spec review",
        "One pull request for each spec",
        "Tools",
        "Never on the word of a model",
        "Role of the author",
        "Models in the product",
    ]
    lines = [line for line in text.splitlines() if line.strip()]
    assert len(lines) <= 22
    assert len(lines) == len(labels)
    for line, label in zip(lines, labels, strict=True):
        assert line.startswith(f"- **{label}**")
    assert re.search(rf"\b{counts}\b", lines[0])
    assert {SEARCH, ROUTER} <= links(lines[2])
    assert len(re.findall(r"\b\d+\b", lines[2])) >= 2
    for term in ("Codex", "Claude Code", "different models make different mistakes"):
        assert term in lines[5]
    for term in (
        "defined the scope and the architecture",
        "approved each spec",
        "reads the report of each evaluation run",
    ):
        assert term in lines[7]
    assert METHOD_LINKS <= links(text)
    assert all(Path(path).exists() for path in METHOD_LINKS)
    assert not re.search(r"\b(deadline|timer|minutes|worktree)\b", text, re.I)


def test_req_s10_25_development_method_section():
    method = readme()["Development method and LLM tools"]
    specs = list(Path("specs").glob("S*.md"))
    total = len({key for path in specs for key in re.findall(r"REQ-S\d\d-\d\d", path.read_text())})
    counts = f"{len(specs)} specs with {total} numbered requirements"
    check_method(method, counts)
    for old, new in [
        (str(total), str(total - 1)),
        ("Codex", "Deadline Codex"),
        (items(method)[3], ""),
        (f"({ROUTER})", ""),
        ("approved each spec", ""),
        ("different models make different mistakes", ""),
    ]:
        with pytest.raises(AssertionError):
            check_method(method.replace(old, new), counts)
