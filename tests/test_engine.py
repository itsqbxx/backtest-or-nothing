"""Engine rule tests on synthetic candles (no network).

Conditions compare the close with constants, so every signal is easy to see from the closes.
The warmup closes are 50, below every entry threshold used here.
"""

from __future__ import annotations

import re

import pandas as pd
import pytest

from backtester.engine import ENGINE_VERSION, WARMUP_BARS, run_backtest
from backtester.schema import StrategyValidationError, parse_strategy

START = pd.Timestamp("2024-01-01", tz="UTC")


def operand(x) -> dict:
    if isinstance(x, int | float):
        return {"value": x}
    if isinstance(x, tuple):
        return {"ind": x[0], "period": x[1]}
    return {"ind": x}


def cond(left, op, right) -> dict:
    return {"left": operand(left), "op": op, "right": operand(right)}


def setup(window_closes, entry, exit, warmup_bars=WARMUP_BARS, **overrides):
    closes = [50.0] * warmup_bars + [float(c) for c in window_closes]
    index = pd.date_range(START - warmup_bars * pd.Timedelta(days=1), periods=len(closes), freq="D")
    candles = pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1.0},
        index=pd.DatetimeIndex(index, name="open_time"),
    )
    end = START + (len(window_closes) - 1) * pd.Timedelta(days=1)
    data = {
        "schema_version": 1,
        "asset": "TESTUSDT",
        "timeframe": "1d",
        "start": f"{START:%Y-%m-%d}",
        "end": f"{end:%Y-%m-%d}",
        "direction": "long",
        "entry": entry,
        "exit": exit,
        "sizing": {"type": "equity_pct", "value": 100},
        "stop_loss_pct": None,
        "take_profit_pct": None,
        "costs": {"fee_pct": 0, "slippage_pct": 0},
        "initial_capital": 100000,
    }
    data.update(overrides)
    return parse_strategy(data), candles


ABOVE_100 = [cond("close", "above", 100)]
BELOW_90 = [cond("close", "below", 90)]


def day(i: int) -> pd.Timestamp:
    return START + i * pd.Timedelta(days=1)


def test_enters_on_state_change_and_exits_on_state():
    result = run_backtest(*setup([50, 110, 120, 80, 85], ABOVE_100, BELOW_90))

    assert result.num_trades == 1
    trade = result.trades[0]
    assert (trade.entry_time, trade.entry_price) == (day(1), 110.0)
    assert (trade.exit_time, trade.exit_price) == (day(3), 80.0)
    assert trade.exit_reason == "exit_signal"
    assert result.final_equity == pytest.approx(100000 / 110 * 80)
    assert result.total_return_pct == pytest.approx((80 / 110 - 1) * 100)


def test_no_entry_while_condition_stays_true():
    # True from the second candle on: one entry only, then held to the end.
    result = run_backtest(*setup([50, 110, 120, 130, 140], ABOVE_100, BELOW_90))
    assert result.num_trades == 1
    assert result.trades[0].entry_time == day(1)


def test_condition_true_on_first_window_candle_waits_for_fresh_signal():
    # Warmup closes are 50, so the condition turns true exactly on the first window candle.
    result = run_backtest(*setup([110, 120, 80, 110, 120], ABOVE_100, BELOW_90))

    assert result.num_trades == 1
    assert result.trades[0].entry_time == day(3)


def test_reentry_needs_a_new_state_change():
    closes = [50, 110, 85, 110, 120, 50, 120, 130]
    result = run_backtest(*setup(closes, ABOVE_100, BELOW_90))

    assert [(t.entry_time, t.exit_time) for t in result.trades] == [
        (day(1), day(2)),
        (day(3), day(5)),
        (day(6), day(7)),
    ]


def test_entry_and_exit_on_same_candle_while_flat_does_nothing():
    always_true_exit = [cond("close", "below", 1000)]
    result = run_backtest(*setup([50, 110, 120, 130], ABOVE_100, always_true_exit))
    assert result.num_trades == 0
    assert result.final_equity == 100000


def test_fresh_entry_signal_blocks_exit_in_position():
    exit_above_130 = [cond("close", "above", 130)]
    # Day 3: entry state goes false -> true while the exit is true: nothing happens.
    # Day 4: entry state stays true (no fresh signal), exit is true: exit at 145.
    result = run_backtest(*setup([50, 110, 90, 140, 145, 150], ABOVE_100, exit_above_130))

    assert result.num_trades == 1
    assert (result.trades[0].exit_time, result.trades[0].exit_price) == (day(4), 145.0)


def test_open_position_is_closed_at_last_close():
    result = run_backtest(*setup([50, 110, 120, 125], ABOVE_100, BELOW_90))

    trade = result.trades[0]
    assert (trade.exit_time, trade.exit_price) == (day(3), 125.0)
    assert trade.exit_reason == "end_of_window"


def test_no_entry_on_last_candle():
    result = run_backtest(*setup([50, 50, 110], ABOVE_100, BELOW_90))
    assert result.num_trades == 0


def test_costs_are_charged_on_entry_and_exit():
    strategy, candles = setup(
        [50, 110, 110, 80], ABOVE_100, BELOW_90, costs={"fee_pct": 0.05, "slippage_pct": 0.02}
    )
    result = run_backtest(strategy, candles)

    c = 0.0007
    notional = 100000 / (1 + c)
    trade = result.trades[0]
    assert trade.entry_cost == pytest.approx(notional * c)
    # The exit cost is charged on the entry notional, not on the exit value.
    assert trade.exit_cost == pytest.approx(notional * c)
    assert result.final_equity == pytest.approx(notional / 110 * 80 - notional * c)
    # Equity on the entry candle already includes the entry cost.
    assert result.equity.iloc[1] == pytest.approx(notional)


def test_exit_cost_does_not_depend_on_exit_price():
    costs = {"fee_pct": 0.05, "slippage_pct": 0.02}
    win = run_backtest(*setup([50, 110, 220], ABOVE_100, BELOW_90, costs=costs))
    loss = run_backtest(*setup([50, 110, 55], ABOVE_100, BELOW_90, costs=costs))

    assert win.trades[0].exit_price == 220.0
    assert loss.trades[0].exit_price == 55.0
    assert win.trades[0].exit_cost == pytest.approx(loss.trades[0].exit_cost)


def test_equity_drawdown_and_buy_and_hold():
    result = run_backtest(*setup([50, 110, 132, 99, 121], ABOVE_100, BELOW_90))

    assert result.equity.tolist() == pytest.approx([100000, 100000, 120000, 90000, 110000])
    assert result.equity.index[0] == START
    assert result.max_drawdown_pct == pytest.approx(-25.0)
    assert result.total_return_pct == pytest.approx(10.0)
    assert result.buy_and_hold_pct == pytest.approx((121 / 50 - 1) * 100)


def test_no_trades_means_no_drawdown():
    result = run_backtest(*setup([50, 60, 70], ABOVE_100, BELOW_90))
    assert result.num_trades == 0
    assert result.max_drawdown_pct == 0.0
    assert result.total_return_pct == 0.0


def test_partial_equity_sizing_keeps_the_rest_in_cash():
    strategy, candles = setup(
        [50, 110, 220], ABOVE_100, BELOW_90, sizing={"type": "equity_pct", "value": 50}
    )
    result = run_backtest(strategy, candles)
    assert result.final_equity == pytest.approx(50000 + 50000 * 2)


def test_crosses_above_and_below():
    entry = [cond("close", "crosses_above", 100)]
    exit = [cond("close", "crosses_below", 100)]
    # Day 2: 100 -> 101 is a cross (previous value equal to the level counts).
    # Day 4: 101 -> 99 crosses below.
    result = run_backtest(*setup([50, 100, 101, 101, 99, 98], entry, exit))

    assert [(t.entry_time, t.exit_time) for t in result.trades] == [(day(2), day(4))]


def test_entry_conditions_use_and_exit_conditions_use_or():
    entry = [cond("close", "above", 100), cond("close", "below", 130)]
    exit = [cond("close", "below", 90), cond("close", "above", 150)]
    # Day 1: 140 fails the second entry condition. Day 3: 120 enters. Day 4: 160 exits.
    result = run_backtest(*setup([50, 140, 50, 120, 160, 170], entry, exit))

    assert [(t.entry_time, t.exit_time) for t in result.trades] == [(day(3), day(4))]


def test_indicator_operands():
    entry = [cond(("sma", 2), "above", ("ema", 3))]
    exit = [cond(("rsi", 2), "below", 40)]
    strategy, candles = setup([50, 60, 70, 80, 60, 40, 30, 50], entry, exit)
    result = run_backtest(strategy, candles)
    assert result.num_trades >= 1


def test_rejects_too_little_warmup():
    strategy, candles = setup([50, 110], ABOVE_100, BELOW_90, warmup_bars=WARMUP_BARS - 1)
    with pytest.raises(ValueError, match=f"need at least {WARMUP_BARS} candles before start"):
        run_backtest(strategy, candles)


def test_indicator_without_enough_history_is_an_error():
    entry = [cond("close", "above", ("sma", WARMUP_BARS + 1))]
    with pytest.raises(ValueError, match=r"sma\(301\) has no value"):
        run_backtest(*setup([50, 110], entry, BELOW_90))


def test_rejects_candles_that_do_not_cover_the_window():
    strategy, candles = setup([50, 110, 120], ABOVE_100, BELOW_90)
    with pytest.raises(ValueError, match="last window candle"):
        run_backtest(strategy, candles.iloc[:-1])


def test_risk_pct_sizing_invests_risk_over_stop_of_the_equity():
    # risk 1 % with a 5 % stop: 20 % of the equity; a stop-out loses 1 % of the equity.
    strategy, candles = setup(
        [50, 110, 108, 108], ABOVE_100, BELOW_90, stop_loss_pct=5,
        sizing={"type": "risk_pct", "value": 1},
    )
    result = run_backtest(strategy, with_bars(candles, {2: (110, 111, 100)}))

    (trade,) = result.trades
    assert trade.units * trade.entry_price == pytest.approx(20000)
    assert trade.pnl == pytest.approx(-1000)
    assert result.final_equity == pytest.approx(99000)


def test_risk_pct_sizing_uses_the_equity_at_entry():
    # The first trade loses 1 000 (stop); the second entry sizes 20 % of the 99 000 left.
    strategy, candles = setup(
        [50, 110, 108, 50, 110, 110], ABOVE_100, BELOW_90, stop_loss_pct=5,
        sizing={"type": "risk_pct", "value": 1},
    )
    result = run_backtest(strategy, with_bars(candles, {2: (110, 111, 100)}))

    first, second = result.trades
    assert second.units * second.entry_price == pytest.approx(0.2 * 99000)


def test_risk_pct_needs_no_leverage():
    with pytest.raises(StrategyValidationError, match="position of 200% of equity"):
        setup([50, 110], ABOVE_100, BELOW_90, stop_loss_pct=1,
              sizing={"type": "risk_pct", "value": 2})
    strategy, _ = setup([50, 110], ABOVE_100, BELOW_90, stop_loss_pct=1,
                        sizing={"type": "risk_pct", "value": 1})
    assert strategy.sizing.value == 1  # exactly 100 % is allowed


# Stop loss and take profit (docs/engine-rules.md, rules 18-20 and decision 12). In these
# tests the entry is at the close of window candle 1 (110), so a 5 % stop is at 104.5 and a
# 10 % take profit at 121; all costs are 0 and the whole equity (100 000) is invested.


def with_bars(candles: pd.DataFrame, bars: dict[int, tuple[float, float, float]]) -> pd.DataFrame:
    """Set (open, high, low) of window candles by their position in the window."""
    candles = candles.copy()
    for i, (open_, high, low) in bars.items():
        candles.loc[day(i), ["open", "high", "low"]] = [open_, high, low]
    return candles


def run_levels(closes, bars, exit=BELOW_90, **levels):
    strategy, candles = setup(closes, ABOVE_100, exit, **levels)
    return run_backtest(strategy, with_bars(candles, bars))


UNITS = 100000 / 110


@pytest.mark.parametrize(
    ("bar", "reason", "price", "both"),
    [
        ((110, 111, 100), "stop_loss", 104.5, False),  # low reaches the stop
        ((100, 102, 98), "stop_loss", 100, False),  # opens below the stop: fills at the open
        ((112, 125, 111), "take_profit", 121, False),  # high reaches the take profit
        ((130, 131, 125), "take_profit", 130, False),  # opens above it: fills at the open
        ((110, 125, 100), "stop_loss", 104.5, True),  # both inside the candle: the stop
        ((130, 131, 100), "take_profit", 130, False),  # opens above the take profit: it came first
        ((100, 125, 99), "stop_loss", 100, False),  # opens below the stop: it came first
    ],
)
def test_stop_loss_and_take_profit_fills(bar, reason, price, both):
    result = run_levels([50, 110, 108, 108], {2: bar}, stop_loss_pct=5, take_profit_pct=10)

    (trade,) = result.trades
    assert (trade.exit_time, trade.exit_reason) == (day(2), reason)
    assert trade.exit_price == pytest.approx(price)
    assert trade.both_levels_hit is both
    assert (trade.stop_price, trade.take_profit_price) == (pytest.approx(104.5), pytest.approx(121))
    assert result.final_equity == pytest.approx(UNITS * price)
    # The equity on the exit candle is the cash after the exit, not the value at the close.
    assert result.equity.iloc[2] == pytest.approx(UNITS * price)


def test_only_the_level_that_is_set_counts():
    result = run_levels([50, 110, 108, 108], {2: (110, 125, 100)}, take_profit_pct=10)
    (trade,) = result.trades
    assert (trade.exit_reason, trade.exit_price, trade.both_levels_hit) == (
        "take_profit", pytest.approx(121), False
    )


def test_levels_are_not_checked_on_the_entry_candle():
    bars = {1: (60, 130, 40)}
    result = run_levels([50, 110, 108, 108], bars, stop_loss_pct=5, take_profit_pct=10)
    (trade,) = result.trades
    assert trade.exit_reason == "end_of_window"


def test_stop_loss_comes_before_an_exit_signal_on_the_same_candle():
    result = run_levels([50, 110, 80, 80], {2: (110, 110, 80)}, stop_loss_pct=5)
    (trade,) = result.trades
    assert (trade.exit_reason, trade.exit_price) == ("stop_loss", pytest.approx(104.5))


def test_no_entry_on_the_candle_of_a_level_exit():
    # Stop at 88. Candle 3 hits it and closes at 105: a fresh entry signal (95 -> 105), but
    # the stop was the candle's one action; candle 4 is no fresh signal any more.
    result = run_levels([50, 110, 95, 105, 106], {3: (95, 105, 85)}, stop_loss_pct=20)
    (trade,) = result.trades
    assert (trade.exit_time, trade.exit_reason) == (day(3), "stop_loss")


def test_stop_loss_alone_can_be_the_only_exit():
    result = run_levels([50, 110, 120, 106], {3: (110, 110, 100)}, exit=[], stop_loss_pct=5)
    (trade,) = result.trades
    assert (trade.exit_reason, trade.exit_price) == ("stop_loss", pytest.approx(104.5))


def test_level_exit_costs_use_the_entry_notional():
    strategy, candles = setup(
        [50, 110, 108, 108], ABOVE_100, BELOW_90, stop_loss_pct=5,
        costs={"fee_pct": 0.05, "slippage_pct": 0.02},
    )
    result = run_backtest(strategy, with_bars(candles, {2: (110, 111, 100)}))

    c = 0.0007
    notional = 100000 / (1 + c)
    (trade,) = result.trades
    assert trade.exit_cost == pytest.approx(notional * c)
    assert result.final_equity == pytest.approx(notional / 110 * 104.5 - notional * c)


def test_missing_low_is_an_error_when_levels_are_used():
    strategy, candles = setup([50, 110, 108], ABOVE_100, BELOW_90, stop_loss_pct=5)
    with pytest.raises(ValueError, match="'low' column"):
        run_backtest(strategy, candles.drop(columns="low"))


# Rule 19 decided on 1m candles. Window candle 2 is (open 110, high 125, low 100): it reaches
# both the stop (104.5) and the take profit (121) of the trade entered at 110.
BOTH = {2: (110, 125, 100)}
MINUTE = pd.Timedelta(minutes=1)


def minutes(rows: list[tuple[float, float, float]], start: pd.Timestamp | None = None):
    """1m candles (open, high, low) from ``start`` (window candle 2), one per minute."""
    start = day(2) if start is None else start
    index = pd.DatetimeIndex([start + i * MINUTE for i in range(len(rows))], name="open_time")
    frame = pd.DataFrame(rows, columns=["open", "high", "low"], index=index, dtype="float64")
    return frame.assign(close=frame["open"], volume=1.0)


def run_minutes(rows):
    strategy, candles = setup([50, 110, 108, 108], ABOVE_100, BELOW_90, stop_loss_pct=5,
                              take_profit_pct=10)
    return run_backtest(strategy, with_bars(candles, BOTH), {day(2): minutes(rows)})


@pytest.mark.parametrize(
    ("rows", "reason", "price", "resolution", "minute"),
    [
        ([(110, 112, 109), (112, 122, 111), (118, 119, 100)], "take_profit", 121, "1m", 1),
        ([(110, 111, 104), (105, 125, 105)], "stop_loss", 104.5, "1m", 0),
        ([(110, 111, 109), (122, 125, 100)], "take_profit", 122, "1m", 1),  # opens above it
        ([(110, 111, 109), (103, 125, 100)], "stop_loss", 103, "1m", 1),  # opens below it
        ([(110, 111, 109), (110, 125, 100)], "stop_loss", 104.5, "same_minute", 1),
    ],
)
def test_both_levels_in_one_candle_are_decided_on_1m_candles(
    rows, reason, price, resolution, minute
):
    result = run_minutes(rows)

    (trade,) = result.trades
    assert (trade.exit_time, trade.exit_reason) == (day(2), reason)
    assert trade.exit_price == pytest.approx(price)
    assert trade.both_levels_hit is True
    assert trade.levels_resolution == resolution
    assert trade.resolution_minute == day(2) + minute * MINUTE
    assert result.final_equity == pytest.approx(UNITS * price)


def test_without_1m_candles_the_stop_is_assumed():
    result = run_levels([50, 110, 108, 108], BOTH, stop_loss_pct=5, take_profit_pct=10)
    (trade,) = result.trades
    assert (trade.exit_reason, trade.both_levels_hit) == ("stop_loss", True)
    assert (trade.levels_resolution, trade.resolution_minute) == (None, None)


def test_1m_candles_that_reach_neither_level_are_an_error():
    with pytest.raises(ValueError, match="reach neither the stop loss nor the take profit"):
        run_minutes([(110, 111, 109), (110, 120, 105)])


def test_1m_candles_only_matter_where_one_candle_reaches_both_levels():
    strategy, candles = setup([50, 110, 108, 108], ABOVE_100, BELOW_90, stop_loss_pct=5,
                              take_profit_pct=10)
    candles = with_bars(candles, {2: (110, 111, 100)})  # only the stop
    result = run_backtest(strategy, candles, {day(2): minutes([(110, 125, 110)])})
    (trade,) = result.trades
    assert (trade.exit_reason, trade.both_levels_hit, trade.levels_resolution) == (
        "stop_loss", False, None
    )


def test_result_has_the_used_indicators_over_the_window():
    entry = [cond(("sma", 3), "above", ("ema", 2)), cond("close", "above", 100)]
    exit = [cond(("sma", 3), "below", 90), cond(("rsi", 2), "above", 99)]
    strategy, candles = setup([50, 110, 120, 80, 85], entry, exit)

    result = run_backtest(strategy, candles)

    assert list(result.indicators) == ["sma(3)", "ema(2)", "rsi(2)"]
    sma = result.indicators["sma(3)"]
    assert sma.name == "sma(3)"
    assert list(sma.index) == list(result.equity.index)
    assert list(sma) == pytest.approx([50, 70, 280 / 3, 310 / 3, 95])


def test_close_is_not_listed_as_an_indicator():
    result = run_backtest(*setup([50, 110], ABOVE_100, BELOW_90))
    assert result.indicators == {}


def test_engine_version_is_a_version_string():
    assert re.fullmatch(r"\d+\.\d+\.\d+", ENGINE_VERSION)
