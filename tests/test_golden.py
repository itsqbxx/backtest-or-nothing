"""Reference tests: data and backtest results must match TextToQuant.

The expected numbers live in tests/golden_results.json and must never be edited to make a
test pass. When a test fails, find the cause of the difference.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from backtester.data import load_candles
from backtester.engine import WARMUP_BARS, run_backtest
from backtester.schema import parse_strategy

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN = json.loads((REPO_ROOT / "tests" / "golden_results.json").read_text(encoding="utf-8"))
CACHE_DIR = REPO_ROOT / "data"

pytestmark = pytest.mark.network


def _data_id(case: dict) -> str:
    return f"{case['symbol']}-{case['timeframe']}"


def _backtest_params() -> list:
    params = []
    for case in GOLDEN["backtests"]:
        marks = [pytest.mark.skip(reason=case["skip_reason"])] if "skip_reason" in case else []
        params.append(pytest.param(case, id=case["id"], marks=marks))
    return params


def _load_window(case: dict, warmup_bars: int = 0) -> pd.DataFrame:
    return load_candles(
        case["symbol"],
        case["timeframe"],
        date.fromisoformat(case["start"]),
        date.fromisoformat(case["end"]),
        warmup_bars=warmup_bars,
        cache_dir=CACHE_DIR,
    )


@pytest.mark.parametrize(
    "case", [c for c in GOLDEN["data"] if "num_candles" in c], ids=_data_id
)
def test_window_candle_count(case):
    candles = _load_window(case)
    assert len(candles) == case["num_candles"]


@pytest.mark.parametrize("case", GOLDEN["data"], ids=_data_id)
def test_window_first_and_last_close(case):
    candles = _load_window(case)
    assert candles.index[0] == pd.Timestamp(case["start"], tz="UTC")
    assert candles.index[-1].normalize() == pd.Timestamp(case["end"], tz="UTC")
    assert candles["close"].iloc[0] == pytest.approx(case["first_close"], abs=1e-9)
    assert candles["close"].iloc[-1] == pytest.approx(case["last_close"], abs=1e-9)


@pytest.mark.parametrize("case", GOLDEN["data"], ids=_data_id)
def test_warmup_candles_before_start(case):
    candles = _load_window(case, warmup_bars=case["warmup_bars"])
    before_start = candles.index < pd.Timestamp(case["start"], tz="UTC")
    assert before_start.sum() == case["candles_before_start"]


@pytest.mark.parametrize("case", _backtest_params())
def test_golden_backtest(case):
    undefined = [m for m, spec in case["expected"].items() if spec["abs_tol"] is None]
    if undefined:
        pytest.fail(f"{case['id']}: no tolerance defined in golden_results.json for {undefined}")

    text = (REPO_ROOT / case["strategy_file"]).read_text(encoding="utf-8")
    strategy = parse_strategy(text)
    candles = load_candles(
        strategy.asset,
        strategy.timeframe,
        strategy.start,
        strategy.end,
        warmup_bars=WARMUP_BARS,
        cache_dir=CACHE_DIR,
    )
    result = run_backtest(strategy, candles)

    mismatches = []
    for metric, spec in case["expected"].items():
        actual = getattr(result, metric)
        if abs(actual - spec["value"]) > spec["abs_tol"]:
            expected = f"{spec['value']} ± {spec['abs_tol']}"
            mismatches.append(f"{metric}: expected {expected}, got {actual}")
    hints = "".join(f"\n  hint: {hint}" for hint in case["hints"])
    assert not mismatches, (
        f"{case['id']} differs from TextToQuant:\n  " + "\n  ".join(mismatches) + hints
    )
