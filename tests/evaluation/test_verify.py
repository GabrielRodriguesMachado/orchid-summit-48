import json

import pytest

from evaluation import publish, run, verify


@pytest.fixture
def bundle(fake, tmp_path):
    root = tmp_path / "reports"
    assert verify.main(root) == 0
    root.mkdir()
    assert verify.main(root) == 0
    assert run.main(["--rounds", "1"]) == 0
    path = root / "example"
    publish.publish(fake.out, path)
    path.with_suffix(".md").write_bytes((fake.out / "summary.md").read_bytes())
    (root / "latest.json").write_bytes((path / "summary.json").read_bytes())
    return path


def test_req_s17_37_publish_omits_fields_and_writes_compact_json(bundle, fake):
    assert {p.name for p in bundle.iterdir()} == {
        "run.json",
        "summary.json",
        "conversations.json",
        "retrieval.json",
        "selftest.json",
        "round-1.json",
    }
    for file in bundle.iterdir():
        data = fake.read(file.stem)
        if file.stem == "run":
            del data["base_url"]
        if file.stem == "conversations":
            del data[0]["turns"][0]["sources"]
        if file.stem in ("round-1", "selftest"):
            del data[0]["sources"]
            assert data[0]["answer"] and data[0]["verdict"]
        if file.stem == "round-1":
            assert data[0]["steps"][0]["body"]["sources"] == ["page"]
        assert file.read_text() == json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"


@pytest.mark.parametrize(
    "damage",
    [
        "folder",
        "retrieval.json",
        "base_url",
        "round-1",
        "selftest",
        "conversations",
        "summary.json",
        "latest.json",
        "Rounds",
        "Routes",
        "Gate",
    ],
)
def test_req_s17_38_verify_checks_bundles_tables_and_latest(bundle, fake, damage, capsys):
    root = bundle.parent
    assert verify.main(root) == 0
    assert run.main(["--rounds", "1"]) == 0
    report = bundle.with_suffix(".md")
    text = (fake.out / "summary.md").read_text()
    assert "Change" in text
    report.write_text(text)
    publish.publish(fake.out, bundle)
    (root / "latest.json").write_bytes((bundle / "summary.json").read_bytes())
    assert verify.main(root) == 0
    if damage == "folder":
        bundle.rename(root / "moved")
    elif damage == "retrieval.json":
        (bundle / damage).unlink()
    elif damage in ("summary.json", "latest.json"):
        path = (root if damage == "latest.json" else bundle) / damage
        data = json.loads(path.read_text())
        data["lines"]["Cases"]["mean"] = 1
        path.write_text(json.dumps(data))
    elif damage in ("Rounds", "Routes", "Gate"):
        before, after = {
            "Rounds": ("1 of 1", "0 of 1"),
            "Routes": ("general | general | 1", "general | general | 2"),
            "Gate": ("Gate: passed", "Gate: failed"),
        }[damage]
        report.write_text(text.replace(before, after, 1))
    else:
        name = "run" if damage == "base_url" else damage
        (bundle / f"{name}.json").write_bytes((fake.out / f"{name}.json").read_bytes())
    capsys.readouterr()
    assert verify.main(root) == 1
    assert damage in capsys.readouterr().out


@pytest.mark.parametrize("damage", ["Commit", "Start time", "round-9", "summary.json.lines.Cases", "duplicate"])
def test_req_s17_38_verify_checks_header_rounds_and_case_ids(bundle, damage, capsys):
    path = bundle / "round-1.json"
    report = bundle.with_suffix(".md")
    if damage == "round-9":
        path.rename(bundle / "round-9.json")
    elif damage == "summary.json.lines.Cases":
        path.unlink()
    elif damage == "duplicate":
        path.write_text(json.dumps(json.loads(path.read_text()) * 2))
    else:
        report.write_text(report.read_text().replace(damage, "edited"))
    capsys.readouterr()
    assert verify.main(bundle.parent) == 1
    assert damage in capsys.readouterr().out
