"""A backtest on loaded candles, with rule 19 decided on 1m candles.

The engine is pure, so the 1m candles it needs come from here: a first run finds the candles
in which a trade reached both of its levels, ``data.load_minute_candles`` downloads the 1m
candles inside them, and a second run decides those trades. Used by the API and the CLI.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from backtester import data
from backtester.engine import BacktestResult, run_backtest
from backtester.schema import Strategy

MinuteLoader = Callable[[str, str, list[pd.Timestamp]], dict[pd.Timestamp, pd.DataFrame]]


@dataclass(frozen=True)
class Backtest:
    result: BacktestResult  # rule 19 decided on 1m candles
    # The same strategy with the stop assumed whenever one candle reached both levels (rule
    # 19 before engine 1.2.0); identical to ``result`` when no candle did.
    stop_first: BacktestResult
    minute_candles: dict[pd.Timestamp, pd.DataFrame]  # by the open time of their candle


def run_with_minutes(
    strategy: Strategy,
    candles: pd.DataFrame,
    *,
    load_minutes: MinuteLoader = data.load_minute_candles,
) -> Backtest:
    """Run ``strategy``; download 1m candles only for candles that reached both levels."""
    stop_first = run_backtest(strategy, candles)
    times = [trade.exit_time for trade in stop_first.trades if trade.both_levels_hit]
    if not times:
        return Backtest(stop_first, stop_first, {})
    minutes = load_minutes(strategy.asset, strategy.timeframe, times)
    return Backtest(run_backtest(strategy, candles, minutes), stop_first, minutes)


def data_sha256(backtest: Backtest, candles: pd.DataFrame) -> str:
    """SHA-256 of every candle the run used: ``candles`` plus the 1m candles, if any."""
    if not backtest.minute_candles:
        return data.candles_sha256(candles)
    return data.candles_sha256(pd.concat([candles, *backtest.minute_candles.values()]))
