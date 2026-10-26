"""Tests for the command line interface."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backtester.cli import main

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_invalid_strategy_exits_with_code_2(tmp_path, capsys):
    strategy = json.loads((REPO_ROOT / "examples" / "sol_sma15_sma30.json").read_text("utf-8"))
    strategy["entry"][0]["left"]["ind"] = "wma"
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(strategy), encoding="utf-8")

    assert main(["run", str(path), "--cache-dir", str(tmp_path)]) == 2
    assert "unknown indicator 'wma'; allowed: close, sma, ema, rsi" in capsys.readouterr().err


def test_missing_file_exits_with_code_2(tmp_path, capsys):
    assert main(["run", str(tmp_path / "missing.json")]) == 2
    assert "cannot read" in capsys.readouterr().err


@pytest.mark.network
def test_runs_example_strategy(capsys):
    path = REPO_ROOT / "examples" / "sol_sma15_sma30.json"
    assert main(["run", str(path), "--cache-dir", str(REPO_ROOT / "data")]) == 0
    out = capsys.readouterr().out
    assert "SOLUSDT 1d  2023-10-24 .. 2026-10-23" in out
    assert "Trades                 15" in out
