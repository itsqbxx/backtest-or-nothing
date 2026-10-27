"""Deterministic backtest engine.

Pure computation only: no network, no AI, no file I/O.
See docs/engine-rules.md for the rules the engine must follow.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from backtester import metrics
from backtester.indicators import indicator
from backtester.schema import Condition, Operand, Strategy

# Stored with every run. Bump it with every change that can change a result, so a stored
# result can always be traced to the rules that produced it.
ENGINE_VERSION = "1.0.0"

# Indicators need at least this many candles before the window start.
WARMUP_BARS = 300

# Candles before the window start on which indicator values must exist: the state change
# needs the previous candle, and a cross on the previous candle needs the one before it.
_LOOKBACK = 2


@dataclass(frozen=True)
class Trade:
    entry_time: pd.Timestamp
    entry_price: float
    exit_time: pd.Timestamp
    exit_price: float
    units: float
    entry_cost: float
    exit_cost: float
    pnl: float  # net of both costs
    return_pct: float  # pnl relative to the cash spent on the entry, costs included
    exit_reason: str  # "exit_signal" or "end_of_window"


@dataclass(frozen=True)
class BacktestResult:
    total_return_pct: float
    max_drawdown_pct: float
    num_trades: int
    buy_and_hold_pct: float
    final_equity: float
    equity: pd.Series  # equity at every close of the window, indexed by candle open time
    trades: tuple[Trade, ...]
    # Every indicator the strategy uses except close, over the window, keyed by its label
    # (e.g. "sma(15)"), in the order the conditions first use it.
    indicators: dict[str, pd.Series]


@dataclass
class _Position:
    entry_pos: int
    entry_price: float
    units: float
    notional: float  # position value at entry, without costs
    entry_cost: float


def run_backtest(strategy: Strategy, candles: pd.DataFrame) -> BacktestResult:
    """Run ``strategy`` on ``candles``: warmup candles followed by the backtest window.

    Candles after the window end are ignored. Raises ValueError when the candles do not
    cover the window or the warmup, and NotImplementedError for Stage 4 features.
    """
    _reject_unsupported(strategy)
    close = _close_series(candles)
    first, stop = _window_positions(close.index, strategy)

    cache: dict[tuple[str, int | None], pd.Series] = {}
    entry_state = np.logical_and.reduce(
        [_condition_state(c, close, first, cache) for c in strategy.entry]
    )
    exit_state = (
        np.logical_or.reduce([_condition_state(c, close, first, cache) for c in strategy.exit])
        if strategy.exit
        else np.zeros(len(close), dtype=bool)
    )

    cost_rate = (strategy.costs.fee_pct + strategy.costs.slippage_pct) / 100.0
    allocation_rate = strategy.sizing.value / 100.0
    closes = close.to_numpy()
    times = close.index
    cash = float(strategy.initial_capital)
    position: _Position | None = None
    trades: list[Trade] = []
    equity = np.empty(stop - first)

    def close_position(pos: int, reason: str) -> None:
        nonlocal cash, position
        proceeds = position.units * closes[pos]
        # The exit cost is charged on the entry notional, not on the proceeds, to match
        # TextToQuant (docs/engine-rules.md, decision 4).
        exit_cost = position.notional * cost_rate
        cash += proceeds - exit_cost
        spent = position.notional + position.entry_cost
        pnl = proceeds - exit_cost - spent
        trades.append(
            Trade(
                entry_time=times[position.entry_pos],
                entry_price=position.entry_price,
                exit_time=times[pos],
                exit_price=float(closes[pos]),
                units=position.units,
                entry_cost=position.entry_cost,
                exit_cost=exit_cost,
                pnl=pnl,
                return_pct=pnl / spent * 100.0,
                exit_reason=reason,
            )
        )
        position = None

    for pos in range(first, stop):
        is_first, is_last = pos == first, pos == stop - 1
        # Entry needs a false -> true change inside the window (no entry on the first candle),
        # and no entry on the last candle, where it would be closed again at once.
        entry_signal = bool(entry_state[pos] and not entry_state[pos - 1] and not is_first)
        exit_signal = bool(exit_state[pos])

        if position is None:
            if entry_signal and not exit_signal and not is_last:
                allocation = cash * allocation_rate
                notional = allocation / (1.0 + cost_rate)
                entry_cost = notional * cost_rate
                cash -= notional + entry_cost
                position = _Position(
                    entry_pos=pos,
                    entry_price=float(closes[pos]),
                    units=notional / closes[pos],
                    notional=notional,
                    entry_cost=entry_cost,
                )
        elif exit_signal and not entry_signal:
            close_position(pos, "exit_signal")

        if is_last and position is not None:
            close_position(pos, "end_of_window")

        equity[pos - first] = cash + (position.units * closes[pos] if position else 0.0)

    equity_series = pd.Series(equity, index=times[first:stop], name="equity")
    final_equity = float(equity[-1])
    return BacktestResult(
        total_return_pct=metrics.total_return_pct(final_equity, strategy.initial_capital),
        max_drawdown_pct=metrics.max_drawdown_pct(equity_series),
        num_trades=len(trades),
        buy_and_hold_pct=metrics.buy_and_hold_pct(close.iloc[first:stop]),
        final_equity=final_equity,
        equity=equity_series,
        trades=tuple(trades),
        indicators={
            f"{name}({period})": series.iloc[first:stop].rename(f"{name}({period})")
            for (name, period), series in cache.items()
            if name != "close"
        },
    )


def _reject_unsupported(strategy: Strategy) -> None:
    if strategy.stop_loss_pct is not None:
        raise NotImplementedError("stop_loss_pct is a Stage 4 feature and is not supported yet")
    if strategy.take_profit_pct is not None:
        raise NotImplementedError("take_profit_pct is a Stage 4 feature and is not supported yet")
    if strategy.sizing.type != "equity_pct":
        raise NotImplementedError(
            f"sizing type {strategy.sizing.type!r} is a Stage 4 feature and is not supported yet"
        )


def _close_series(candles: pd.DataFrame) -> pd.Series:
    if "close" not in candles.columns:
        raise ValueError("candles need a 'close' column")
    index = candles.index
    if not isinstance(index, pd.DatetimeIndex) or index.tz is None:
        raise ValueError("candles need a timezone-aware DatetimeIndex of open times")
    if index.has_duplicates or not index.is_monotonic_increasing:
        raise ValueError("candle open times must be unique and increasing")
    close = candles["close"].astype("float64")
    if close.isna().any():
        raise ValueError(f"close is missing on {close.index[close.isna()][0]}")
    return close


def _window_positions(index: pd.DatetimeIndex, strategy: Strategy) -> tuple[int, int]:
    """Positions [first, stop) of the candles that open from start through end (UTC days)."""
    start = pd.Timestamp(strategy.start).tz_localize("UTC")
    end = pd.Timestamp(strategy.end).tz_localize("UTC")
    first = int(index.searchsorted(start, side="left"))
    stop = int(index.searchsorted(end + pd.Timedelta(days=1), side="left"))
    if first == stop:
        raise ValueError(f"no candles between {strategy.start} and {strategy.end}")
    if index[first] != start:
        raise ValueError(f"first window candle opens at {index[first]}, expected {start}")
    if index[stop - 1].normalize() != end:
        raise ValueError(f"last window candle opens at {index[stop - 1]}, expected day {end}")
    if first < WARMUP_BARS:
        raise ValueError(
            f"need at least {WARMUP_BARS} candles before start {strategy.start}, got {first}"
        )
    return first, stop


def _condition_state(
    condition: Condition,
    close: pd.Series,
    first: int,
    cache: dict[tuple[str, int | None], pd.Series],
) -> np.ndarray:
    """Truth value of ``condition`` on every candle (meaningful from ``first - 1`` on)."""
    left = _operand_values(condition.left, close, first, cache)
    right = _operand_values(condition.right, close, first, cache)
    if condition.op == "above":
        return left > right
    if condition.op == "below":
        return left < right
    prev_left = np.concatenate(([np.nan], left[:-1]))
    prev_right = np.concatenate(([np.nan], right[:-1]))
    if condition.op == "crosses_above":
        return (prev_left <= prev_right) & (left > right)
    if condition.op == "crosses_below":
        return (prev_left >= prev_right) & (left < right)
    raise ValueError(f"unknown operator {condition.op!r}")


def _operand_values(
    operand: Operand,
    close: pd.Series,
    first: int,
    cache: dict[tuple[str, int | None], pd.Series],
) -> np.ndarray:
    if operand.value is not None:
        return np.full(len(close), operand.value, dtype="float64")
    key = (operand.ind, operand.period)
    if key not in cache:
        cache[key] = indicator(operand.ind, operand.period, close)
    values = cache[key]
    needed = values.iloc[first - _LOOKBACK :]
    if needed.isna().any():
        missing_at = needed.index[needed.isna()][0]
        raise ValueError(
            f"{operand.label()} has no value on {missing_at}: "
            f"{first} candles before start are not enough history"
        )
    return values.to_numpy()
