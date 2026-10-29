"""Deterministic backtest engine.

Pure computation only: no network, no AI, no file I/O.
See docs/engine-rules.md for the rules the engine must follow.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd

from backtester import metrics
from backtester.indicators import indicator
from backtester.schema import Condition, Operand, Strategy

# Stored with every run. Bump it with every change that can change a result, so a stored
# result can always be traced to the rules that produced it.
ENGINE_VERSION = "1.2.0"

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
    exit_reason: str  # "exit_signal", "stop_loss", "take_profit" or "end_of_window"
    # The exit candle reached both the stop loss and the take profit, and its open did not
    # show which came first (rule 19).
    both_levels_hit: bool = False
    # How rule 19 was decided for such a trade: "1m" (the 1m candles of the exit candle show
    # which level came first), "same_minute" (both in one 1m candle: the stop is assumed) or
    # None (no 1m candles given: the stop is assumed).
    levels_resolution: str | None = None
    resolution_minute: pd.Timestamp | None = None  # open time of the deciding 1m candle
    stop_price: float | None = None  # stop loss level of this trade, if the strategy has one
    take_profit_price: float | None = None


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
    stop_price: float | None
    take_profit_price: float | None


def run_backtest(
    strategy: Strategy,
    candles: pd.DataFrame,
    minute_candles: Mapping[pd.Timestamp, pd.DataFrame] | None = None,
) -> BacktestResult:
    """Run ``strategy`` on ``candles``: warmup candles followed by the backtest window.

    ``minute_candles`` maps the open time of a candle to the 1m candles inside it. When a
    candle reaches both levels of a trade, its 1m candles decide which came first (rule 19);
    without them the stop is assumed. Which candles need them does not depend on the 1m
    candles (only exit prices change), so a first run without them finds those candles.

    Candles after the window end are ignored. Raises ValueError when the candles do not
    cover the window or the warmup, or when 1m candles reach neither level.
    """
    close = _close_series(candles)
    first, stop = _window_positions(close.index, strategy)
    uses_levels = strategy.stop_loss_pct is not None or strategy.take_profit_pct is not None
    opens, highs, lows = (
        _price_column(candles, name, first, stop) if uses_levels else None
        for name in ("open", "high", "low")
    )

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
    allocation_rate = _allocation_rate(strategy)
    closes = close.to_numpy()
    times = close.index
    cash = float(strategy.initial_capital)
    position: _Position | None = None
    trades: list[Trade] = []
    equity = np.empty(stop - first)

    def close_position(
        pos: int,
        reason: str,
        price: float,
        both_levels_hit: bool = False,
        levels_resolution: str | None = None,
        resolution_minute: pd.Timestamp | None = None,
    ) -> None:
        nonlocal cash, position
        proceeds = position.units * price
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
                exit_price=float(price),
                units=position.units,
                entry_cost=position.entry_cost,
                exit_cost=exit_cost,
                pnl=pnl,
                return_pct=pnl / spent * 100.0,
                exit_reason=reason,
                both_levels_hit=both_levels_hit,
                levels_resolution=levels_resolution,
                resolution_minute=resolution_minute,
                stop_price=position.stop_price,
                take_profit_price=position.take_profit_price,
            )
        )
        position = None

    for pos in range(first, stop):
        is_first, is_last = pos == first, pos == stop - 1
        # Entry needs a false -> true change inside the window (no entry on the first candle),
        # and no entry on the last candle, where it would be closed again at once.
        entry_signal = bool(entry_state[pos] and not entry_state[pos - 1] and not is_first)
        exit_signal = bool(exit_state[pos])

        # Stop loss and take profit act during the candle, before its close (rules 18-20);
        # never on the entry candle, whose close is the entry itself (decision 12). A level
        # exit is the candle's one action, so signals on that candle are ignored.
        if position is not None and uses_levels:
            level_exit = _level_exit(position, opens[pos], highs[pos], lows[pos])
            if level_exit is not None:
                if level_exit[2] and minute_candles is not None and times[pos] in minute_candles:
                    level_exit = _minute_level_exit(position, minute_candles[times[pos]])
                close_position(pos, *level_exit)
                equity[pos - first] = cash
                continue

        if position is None:
            if entry_signal and not exit_signal and not is_last:
                allocation = cash * allocation_rate
                notional = allocation / (1.0 + cost_rate)
                entry_cost = notional * cost_rate
                cash -= notional + entry_cost
                entry_price = float(closes[pos])
                position = _Position(
                    entry_pos=pos,
                    entry_price=entry_price,
                    units=notional / entry_price,
                    notional=notional,
                    entry_cost=entry_cost,
                    stop_price=_level(entry_price, strategy.stop_loss_pct, -1),
                    take_profit_price=_level(entry_price, strategy.take_profit_pct, +1),
                )
        elif exit_signal and not entry_signal:
            close_position(pos, "exit_signal", closes[pos])

        if is_last and position is not None:
            close_position(pos, "end_of_window", closes[pos])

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


def _level(entry_price: float, pct: float | None, side: int) -> float | None:
    """Stop loss (side -1) or take profit (side +1) price, ``pct`` percent from the entry."""
    return None if pct is None else entry_price * (1.0 + side * pct / 100.0)


def _level_exit(
    position: _Position, open_: float, high: float, low: float
) -> tuple[str, float, bool] | None:
    """(reason, fill price, both levels hit) when the candle reaches a level, else None.

    A level the candle opens beyond fills at the open (rule 20); the open is the first price
    of the candle, so that level was reached first. Otherwise a reached level fills exactly
    at its price, and when both are reached the stop is assumed (rule 19) and flagged.
    """
    stop, take = position.stop_price, position.take_profit_price
    if stop is not None and open_ <= stop:
        return "stop_loss", float(open_), False
    if take is not None and open_ >= take:
        return "take_profit", float(open_), False
    stop_hit = stop is not None and bool(low <= stop)
    take_hit = take is not None and bool(high >= take)
    if stop_hit:
        return "stop_loss", stop, take_hit
    if take_hit:
        return "take_profit", take, False
    return None


def _minute_level_exit(
    position: _Position, minutes: pd.DataFrame
) -> tuple[str, float, bool, str, pd.Timestamp]:
    """Rule 19 decided on the 1m candles of a candle that reached both levels.

    The first 1m candle that reaches a level decides, filled like a candle (rule 20 included);
    one that reaches both is still undecided, so the stop is assumed.
    """
    for minute, open_, high, low in zip(
        minutes.index, minutes["open"], minutes["high"], minutes["low"], strict=True
    ):
        level_exit = _level_exit(position, open_, high, low)
        if level_exit is not None:
            reason, price, both = level_exit
            return reason, price, True, "same_minute" if both else "1m", minute
    raise ValueError(
        f"the 1m candles from {minutes.index[0]} reach neither the stop loss nor the "
        "take profit, although their candle reaches both"
    )


def _allocation_rate(strategy: Strategy) -> float:
    """Share of the equity at entry that one entry allocates, costs included (decision 4).

    ``risk_pct`` (rule 17): equity x risk_pct / stop_loss_pct, so a stop-out loses about
    ``risk_pct`` percent of the equity.
    """
    sizing = strategy.sizing
    if sizing.type == "equity_pct":
        return sizing.value / 100.0
    if sizing.type == "risk_pct":
        return sizing.value / strategy.stop_loss_pct
    raise ValueError(f"unknown sizing type {sizing.type!r}")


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


def _price_column(candles: pd.DataFrame, name: str, first: int, stop: int) -> np.ndarray:
    """Open, high or low prices, needed by stop loss and take profit."""
    if name not in candles.columns:
        raise ValueError(f"candles need a {name!r} column for stop loss and take profit")
    values = candles[name].astype("float64")
    window = values.iloc[first:stop]
    if window.isna().any():
        raise ValueError(f"{name} is missing on {window.index[window.isna()][0]}")
    return values.to_numpy()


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
