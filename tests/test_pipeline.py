"""Offline tests for backtester.pipeline: the two runs around the 1m candles of rule 19."""

from __future__ import annotations

import pytest
from test_engine import ABOVE_100, BELOW_90, BOTH, day, minutes, setup, with_bars

from backtester.data import candles_sha256
from backtester.pipeline import data_sha256, run_with_minutes


def levels_setup(bars):
    strategy, candles = setup(
        [50, 110, 108, 108], ABOVE_100, BELOW_90, stop_loss_pct=5, take_profit_pct=10
    )
    return strategy, with_bars(candles, bars)


def test_1m_candles_are_loaded_only_for_candles_that_reach_both_levels():
    strategy, candles = levels_setup(BOTH)
    requested = []

    def load_minutes(symbol, timeframe, open_times):
        requested.append((symbol, timeframe, open_times))
        return {day(2): minutes([(110, 122, 109)])}

    backtest = run_with_minutes(strategy, candles, load_minutes=load_minutes)

    assert requested == [("TESTUSDT", "1d", [day(2)])]
    (trade,) = backtest.result.trades
    assert (trade.exit_reason, trade.levels_resolution) == ("take_profit", "1m")
    (assumed,) = backtest.stop_first.trades
    assert (assumed.exit_reason, assumed.levels_resolution) == ("stop_loss", None)
    assert backtest.result.total_return_pct == pytest.approx(10)
    assert backtest.stop_first.total_return_pct == pytest.approx(-5)
    assert list(backtest.minute_candles) == [day(2)]


def test_no_1m_candles_without_a_candle_that_reaches_both_levels():
    strategy, candles = levels_setup({2: (110, 111, 100)})

    def load_minutes(*args):
        raise AssertionError("no 1m candles needed")

    backtest = run_with_minutes(strategy, candles, load_minutes=load_minutes)

    assert backtest.result is backtest.stop_first
    assert backtest.minute_candles == {}
    assert data_sha256(backtest, candles) == candles_sha256(candles)


def test_data_hash_covers_the_1m_candles():
    strategy, candles = levels_setup(BOTH)
    one = run_with_minutes(
        strategy, candles, load_minutes=lambda *a: {day(2): minutes([(110, 122, 109)])}
    )
    other = run_with_minutes(
        strategy, candles, load_minutes=lambda *a: {day(2): minutes([(110, 123, 109)])}
    )

    assert data_sha256(one, candles) != candles_sha256(candles)
    assert data_sha256(one, candles) != data_sha256(other, candles)
