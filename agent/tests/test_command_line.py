import runpy
import sys

import dotenv
import pytest

from agent import main


def test_works_each_named_claim_with_no_run(monkeypatch, capsys):
    monkeypatch.setattr(dotenv, "load_dotenv", lambda override: None)
    worked = []
    monkeypatch.setattr(
        main, "work_claim", lambda claim_id, run_id: worked.append(run_id) or claim_id
    )
    monkeypatch.setattr(sys, "argv", ["agent", "CLM-1001", "CLM-1008"])
    runpy.run_module("agent", run_name="__main__")
    assert capsys.readouterr().out.split() == ["CLM-1001", "CLM-1008"]
    assert worked == [None, None]


def test_no_claim_prints_the_usage(monkeypatch, capsys):
    monkeypatch.setattr(dotenv, "load_dotenv", lambda override: None)
    monkeypatch.setattr(sys, "argv", ["agent"])
    with pytest.raises(SystemExit):
        runpy.run_module("agent", run_name="__main__")
    assert "usage: uv run -m agent" in capsys.readouterr().err
