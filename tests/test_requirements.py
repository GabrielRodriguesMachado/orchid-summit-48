import ast
import re
from collections import Counter
from pathlib import Path


def read_names(root):
    return {
        node.name
        for path in root.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
    }


def problems(specs, names, all_specs=False):
    defined = set()
    errors = set()
    for number, text in specs.items():
        pattern = rf"REQ-S{number}-[0-9]{{2}}"
        defined.update(re.findall(pattern, text))
        lines = Counter(re.findall(rf"^- \*\*({pattern})\*\*", text, re.M))
        errors.update(key for key, count in lines.items() if count > 1)
    covered = set()
    for name in names:
        match = re.match(r"test_req_s(\d\d)_(\d\d)_", name)
        if not match:
            errors.add(name)
        else:
            covered.add(f"REQ-S{match[1]}-{match[2]}")
    active = {key[:7] for key in covered}
    return errors | (covered - defined) | {key for key in defined - covered if all_specs or key[:7] in active}


SPECS = {"01": "REQ-S01-01 REQ-S01-02 REQ-S02-03"}
NAMES = ["test_req_s01_01_first", "test_req_s01_02_second"]


def test_req_s00_53_spec_with_tests_needs_every_requirement():
    assert problems(SPECS, NAMES[:1]) == {"REQ-S01-02"}
    assert not problems(SPECS, NAMES)
    assert not problems(SPECS, [])


def test_req_s00_53_repository_requirements_have_tests(pytestconfig):
    specs = {path.name[1:3]: path.read_text() for path in Path("specs").glob("S[0-9][0-9]-*.md")}
    missing = problems(specs, read_names(Path("tests")), pytestconfig.getoption("--all-specs"))
    assert not missing, sorted(missing)


def test_req_s00_53_marked_test_counts(tmp_path):
    (tmp_path / "test_example.py").write_text("@pytest.mark.integration\ndef test_req_s01_01_case(): pass")
    assert problems(SPECS, read_names(tmp_path)) == {"REQ-S01-02"}


def test_req_s00_54_unknown_requirement_in_test_name_fails():
    assert problems(SPECS, [*NAMES, "test_req_s01_03_unknown"]) == {"REQ-S01-03"}


def test_req_s00_54_duplicate_requirement_line_fails():
    line = "- **REQ-S01-01** rule\n"
    assert problems({"01": line * 2}, []) == {"REQ-S01-01"}
    assert not problems({"01": line + "Tests REQ-S01-01"}, [])


def test_req_s00_55_all_specs_option_fails_spec_without_tests():
    assert problems(SPECS, [], True) == {"REQ-S01-01", "REQ-S01-02"}
