import json
import os
import sys
from unittest.mock import Mock, patch

import pytest
from cryptography.fernet import Fernet

from app import cli


def run(*args):
    with patch.object(sys, "argv", ["cli", *args]):
        cli.main()


def test_req_s00_43_migrate_seed_and_ingest_commands(monkeypatch, capsys):
    monkeypatch.setattr(cli, "migrate", lambda: ["first", "second"])
    seed = Mock()
    monkeypatch.setattr(cli.accounts, "seed", seed)
    monkeypatch.setattr(cli.rag, "ingest", lambda: 23)
    run("migrate")
    run("seed")
    run("ingest")
    seed.assert_called_once_with()
    assert capsys.readouterr().out == "first\nsecond\n23\n"


def test_req_s00_44_keys_prints_four_valid_lines(monkeypatch, capsys):
    pair = Mock(return_value=("private", "public"))
    monkeypatch.setattr(cli.auth, "new_key_pair", pair)
    with patch.dict(os.environ, clear=True):
        run("keys")
        run("keys")
    assert pair.call_count == 2
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 8
    for i in (0, 4):
        assert lines[i].startswith("PII_ENCRYPTION_KEY=")
        Fernet(lines[i].split("=", 1)[1])
        assert lines[i + 1 : i + 3] == ["AUTH_PRIVATE_KEY=private", "AUTH_PUBLIC_KEY=public"]
        assert lines[i + 3].startswith("METRICS_TOKEN=") and len(lines[i + 3].split("=", 1)[1]) >= 43
    assert lines[0] != lines[4] and lines[3] != lines[7]


def test_req_s00_45_token_prints_only_the_token(monkeypatch, capsys):
    issue = Mock(return_value="issued")
    monkeypatch.setattr(cli.auth, "issue_token", issue)
    args = ["token", "--role", "merchant", "--subject", "subject"]
    monkeypatch.setenv("AUTH_PRIVATE_KEY", "private")
    run(*args)
    assert capsys.readouterr().out == "issued\n"
    monkeypatch.delenv("AUTH_PRIVATE_KEY")
    with pytest.raises(SystemExit):
        run(*args)
    assert "AUTH_PRIVATE_KEY" in capsys.readouterr().err
    issue.assert_called_once_with("subject", "merchant", "private")


def test_req_s00_46_reset_and_purge_call_admin(monkeypatch, capsys):
    erase = Mock()
    purge = Mock(return_value={"conversations": 1})
    monkeypatch.setattr(cli.admin, "erase", erase)
    monkeypatch.setattr(cli.admin, "purge", purge)
    with pytest.raises(SystemExit):
        run("purge", "--days", "0")
    purge.assert_not_called()
    erase.assert_not_called()
    run("reset", "merchant")
    erase.assert_called_once_with("merchant", actor="cli")
    run("purge", "--days", "3")
    purge.assert_called_once_with(3)
    assert json.loads(capsys.readouterr().out) == {"conversations": 1}
