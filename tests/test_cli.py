"""Tests for the command line interface."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from backtester import cli
from backtester.cli import main
from backtester.schema import parse_strategy
from backtester.translate import Translation, TranslationError, missing_fields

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


SOL_TEXT = "Kupuj SOL, gdy SMA 15 jest powyżej SMA 30, sprzedawaj, gdy jest poniżej."
SMA = {"ind": "sma", "period": 15}, {"ind": "sma", "period": 30}
SOL_DRAFT = {
    "schema_version": 1,
    "asset": "SOLUSDT",
    "entry": [{"left": SMA[0], "op": "above", "right": SMA[1]}],
    "exit": [{"left": SMA[0], "op": "below", "right": SMA[1]}],
}
BASE_PATH = REPO_ROOT / "examples" / "settings" / "base.json"


def fake_translate(monkeypatch, draft, assumptions=(), unsupported=(), error=None):
    """Replace the DeepSeek call in the CLI; return the list of texts it received."""
    texts = []

    def fake(text):
        texts.append(text)
        if error is not None:
            raise TranslationError(error)
        return Translation(draft, missing_fields(draft), tuple(assumptions), tuple(unsupported))

    monkeypatch.setattr(cli, "translate", fake)
    return texts


def test_translate_with_base_writes_the_example_strategy(monkeypatch, tmp_path, capsys):
    texts = fake_translate(monkeypatch, SOL_DRAFT, assumptions=["SOL jako SOLUSDT."])
    output = tmp_path / "strategy.json"

    code = main(["translate", SOL_TEXT, "--base", str(BASE_PATH), "-o", str(output)])

    out = capsys.readouterr().out
    assert code == 0
    assert texts == [SOL_TEXT]
    assert "assumption: SOL jako SOLUSDT." in out
    assert f"from {BASE_PATH}: timeframe, start, end, direction, sizing" in out
    assert "Wejście: gdy zacznie być spełnione: SMA(15) powyżej SMA(30)." in out
    assert f"saved to {output}" in out
    example = json.loads((REPO_ROOT / "examples" / "sol_sma15_sma30.json").read_text("utf-8"))
    written = json.loads(output.read_text("utf-8"))
    assert written == example
    assert list(written) == list(example)


def test_translate_without_output_prints_json(monkeypatch, capsys):
    fake_translate(monkeypatch, SOL_DRAFT)
    assert main(["translate", SOL_TEXT, "--base", str(BASE_PATH)]) == 0
    out = capsys.readouterr().out
    assert '"asset": "SOLUSDT"' in out
    assert parse_strategy(out[out.index("{"):])


def test_translate_lists_missing_fields(monkeypatch, capsys):
    fake_translate(monkeypatch, SOL_DRAFT)
    assert main(["translate", SOL_TEXT]) == 2
    err = capsys.readouterr().err
    assert "the text does not state: timeframe, start, end" in err
    assert "--base" in err


def test_translate_refuses_unsupported_parts(monkeypatch, tmp_path, capsys):
    fake_translate(monkeypatch, SOL_DRAFT, unsupported=["MACD"])
    output = tmp_path / "strategy.json"
    assert main(["translate", SOL_TEXT, "--base", str(BASE_PATH), "-o", str(output)]) == 2
    assert "  - MACD" in capsys.readouterr().err
    assert not output.exists()


def test_translate_reports_validation_errors(monkeypatch, capsys):
    draft = {**SOL_DRAFT, "entry": [{"left": {"ind": "wma", "period": 5}, "op": "above",
                                     "right": SMA[1]}]}
    fake_translate(monkeypatch, draft)
    assert main(["translate", SOL_TEXT, "--base", str(BASE_PATH)]) == 2
    assert "unknown indicator 'wma'" in capsys.readouterr().err


def test_translate_rejects_rules_in_base(monkeypatch, tmp_path, capsys):
    fake_translate(monkeypatch, SOL_DRAFT)
    base = tmp_path / "base.json"
    base.write_text('{"entry": []}', encoding="utf-8")
    assert main(["translate", SOL_TEXT, "--base", str(base)]) == 2
    assert "cannot contain 'entry'" in capsys.readouterr().err


def test_translate_bad_base_file(monkeypatch, tmp_path, capsys):
    texts = fake_translate(monkeypatch, SOL_DRAFT)
    base = tmp_path / "base.json"
    base.write_text("{not json", encoding="utf-8")
    assert main(["translate", SOL_TEXT, "--base", str(base)]) == 2
    assert main(["translate", SOL_TEXT, "--base", str(tmp_path / "none.json")]) == 2
    err = capsys.readouterr().err
    assert "invalid JSON" in err
    assert "cannot read" in err
    assert texts == []  # no API call is made with a broken base file


def test_translate_api_error_exits_with_code_1(monkeypatch, capsys):
    fake_translate(monkeypatch, SOL_DRAFT, error="DeepSeek API error: HTTP 401: nope")
    assert main(["translate", SOL_TEXT]) == 1
    assert "error: DeepSeek API error: HTTP 401: nope" in capsys.readouterr().err


def test_module_writes_utf8_when_piped():
    result = subprocess.run(
        [sys.executable, "-m", "backtester", "describe",
         str(REPO_ROOT / "examples" / "sol_sma15_sma30.json")],
        capture_output=True,
        cwd=REPO_ROOT,
        check=True,
    )
    assert "Wejście: gdy zacznie być spełnione" in result.stdout.decode("utf-8")


def test_serve_starts_the_api_on_this_computer_only(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kwargs: calls.append((app, kwargs)))
    assert main(["serve"]) == 0
    assert main(["serve", "--port", "9000"]) == 0
    assert calls == [
        ("backtester.api:create_app", {"factory": True, "host": "127.0.0.1", "port": 8000}),
        ("backtester.api:create_app", {"factory": True, "host": "127.0.0.1", "port": 9000}),
    ]
