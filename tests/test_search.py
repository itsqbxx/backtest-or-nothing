"""Offline tests for backtester.search: parameters, ranges, the grid and the train/test split."""

from __future__ import annotations

import pytest
from test_engine import ABOVE_100, BELOW_90, BOTH, START, cond, day, minutes, setup, with_bars

from backtester.engine import run_backtest
from backtester.schema import parse_strategy
from backtester.search import (
    MAX_SEARCH_CANDLE_STEPS,
    MAX_SEARCH_COMBINATIONS,
    SearchSpecError,
    find_parameters,
    max_combinations,
    range_values,
    run_search,
    strategy_with,
    validate_spec,
)

SMA = [cond(("sma", 2), "above", ("sma", 3))]
SMA_EXIT = [cond(("sma", 2), "below", ("sma", 3))]


def strategy_json(n_days: int, entry, exit, **overrides) -> dict:
    """Strategy JSON for the candles of test_engine.setup with ``n_days`` window candles."""
    data = {
        "schema_version": 1,
        "asset": "TESTUSDT",
        "timeframe": "1d",
        "start": f"{START:%Y-%m-%d}",
        "end": f"{day(n_days - 1):%Y-%m-%d}",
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
    return data


def no_minutes(*args):
    raise AssertionError("no 1m candles expected")


def test_a_period_used_in_several_places_is_one_parameter():
    parameters = find_parameters(strategy_json(3, SMA, SMA_EXIT, stop_loss_pct=5))

    assert [(p.id, p.kind, p.current, p.places) for p in parameters] == [
        ("sma(2)", "period", 2, ("entry[0].left", "exit[0].left")),
        ("sma(3)", "period", 3, ("entry[0].right", "exit[0].right")),
        ("stop_loss_pct", "stop_loss_pct", 5, ("stop_loss_pct",)),
    ]


def test_constants_are_grouped_with_the_operand_they_are_compared_with():
    entry = [cond(("rsi", 14), "below", 30), cond("close", "above", 100)]
    exit = [cond(("rsi", 14), "above", 70), cond("close", "below", 100)]
    parameters = find_parameters(strategy_json(3, entry, exit))

    assert [(p.id, p.places, p.indicator) for p in parameters] == [
        ("rsi(14)", ("entry[0].left", "exit[0].left"), "rsi"),
        ("value 30 vs rsi(14)", ("entry[0].right",), "rsi(14)"),
        ("value 100 vs close", ("entry[1].right", "exit[1].right"), "close"),
        ("value 70 vs rsi(14)", ("exit[0].right",), "rsi(14)"),
    ]


def test_strategy_with_changes_every_place_of_a_parameter():
    base = strategy_json(3, SMA, SMA_EXIT, take_profit_pct=10)
    parameters = find_parameters(base)
    changed = strategy_with(base, parameters, {"sma(2)": 5, "take_profit_pct": 12.5})

    assert changed["entry"][0]["left"] == {"ind": "sma", "period": 5}
    assert changed["exit"][0]["left"] == {"ind": "sma", "period": 5}
    assert changed["entry"][0]["right"] == {"ind": "sma", "period": 3}
    assert changed["take_profit_pct"] == 12.5
    assert base["entry"][0]["left"]["period"] == 2  # the base is not modified


@pytest.mark.parametrize(
    ("spec", "integer", "values"),
    [
        ({"from": 5, "to": 20, "step": 5}, True, [5, 10, 15, 20]),
        ({"from": 5, "to": 22, "step": 5}, True, [5, 10, 15, 20]),
        ({"from": 7, "to": 7, "step": 1}, True, [7]),
        ({"from": 0.1, "to": 0.5, "step": 0.1}, False, [0.1, 0.2, 0.3, 0.4, 0.5]),
    ],
)
def test_range_values(spec, integer, values):
    assert range_values(spec, integer) == values


@pytest.mark.parametrize(
    ("spec", "integer", "message"),
    [
        ({"from": 5, "to": 20, "step": 0}, True, "greater than 0"),
        ({"from": 20, "to": 5, "step": 1}, True, "must not be below"),
        ({"from": 5, "to": 20, "step": 2.5}, True, "whole numbers"),
    ],
)
def test_invalid_ranges(spec, integer, message):
    with pytest.raises(ValueError, match=message):
        range_values(spec, integer)


def spec(ranges=None, **overrides) -> dict:
    base = {
        "strategy": strategy_json(5, SMA, SMA_EXIT),
        "ranges": ranges if ranges is not None else {"sma(2)": {"from": 1, "to": 2, "step": 1}},
        "metric": "total_return_pct",
    }
    base.update(overrides)
    return base


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        (spec(metric="sharpe"), "unknown metric 'sharpe'; allowed: total_return_pct"),
        (spec({"ema(9)": {"from": 1, "to": 2, "step": 1}}), "unknown parameter 'ema(9)'"),
        (spec({"sma(2)": {"from": 1, "to": 2}}), "exactly 'from', 'to' and 'step'"),
        (spec({"sma(2)": {"from": "1", "to": 2, "step": 1}}), "must be numbers"),
        (
            spec(
                {
                    "sma(2)": {"from": 1, "to": 300, "step": 1},
                    "sma(3)": {"from": 1, "to": 300, "step": 1},
                }
            ),
            f"90000 combinations, more than the maximum {MAX_SEARCH_COMBINATIONS}",
        ),
        (spec(train_end="2024-01-05"), "must fall after the start"),
        (spec(train_end="5.01.2024"), "train_end must be a date"),
        (spec(extra=1), "unknown field 'extra'"),
        ({"strategy": strategy_json(5, SMA, SMA_EXIT)}, "ranges is required"),
        (spec(strategy={**strategy_json(5, SMA, SMA_EXIT), "asset": "x"}), "strategy.asset"),
    ],
)
def test_invalid_specs_list_the_problem(bad, message):
    with pytest.raises(SearchSpecError) as info:
        validate_spec(bad)
    assert any(message in error for error in info.value.errors), info.value.errors


def test_long_windows_allow_fewer_combinations():
    # 500 days of 15m candles: 48 000 candles, so the work budget allows 5 208 combinations.
    strategy = {**strategy_json(5, SMA, SMA_EXIT), "timeframe": "15m", "end": "2025-05-14"}
    assert max_combinations(parse_strategy(strategy)) == MAX_SEARCH_CANDLE_STEPS // 48_000
    ranges = {
        "sma(2)": {"from": 1, "to": 80, "step": 1},
        "sma(3)": {"from": 1, "to": 80, "step": 1},
    }
    with pytest.raises(SearchSpecError, match="6400 combinations, more than the maximum 5208"):
        validate_spec(spec(ranges, strategy=strategy))
    assert max_combinations(parse_strategy(strategy_json(5, SMA, SMA_EXIT))) == 50_000


def test_parameters_without_a_range_keep_their_value():
    _, _, values = validate_spec(spec())
    assert values == {"sma(2)": [1, 2], "sma(3)": [3]}


CLOSES = [50, 110, 120, 80, 85, 130, 140, 70]
ENTRY = [cond("close", "above", 100)]
EXIT = [cond("close", "below", 90)]


def test_every_combination_matches_a_plain_backtest():
    base = strategy_json(len(CLOSES), ENTRY, EXIT)
    ranges = {
        "value 100 vs close": {"from": 100, "to": 125, "step": 25},
        "value 90 vs close": {"from": 75, "to": 90, "step": 15},
    }
    calls = []
    _, candles = setup(CLOSES, ENTRY, EXIT)
    result = run_search(
        {"strategy": base, "ranges": ranges, "metric": "total_return_pct"},
        candles,
        load_minutes=no_minutes,
        progress=lambda done, total: calls.append((done, total)),
    )

    assert [c.params for c in result.combinations] == [
        {"value 100 vs close": 100, "value 90 vs close": 75},
        {"value 100 vs close": 100, "value 90 vs close": 90},
        {"value 100 vs close": 125, "value 90 vs close": 75},
        {"value 100 vs close": 125, "value 90 vs close": 90},
    ]
    assert calls == [(1, 4), (2, 4), (3, 4), (4, 4)]
    assert result.varied == ("value 100 vs close", "value 90 vs close")
    for combination in result.combinations:
        strategy = parse_strategy(strategy_with(base, result.parameters, combination.params))
        expected = run_backtest(strategy, candles)
        assert combination.metrics["total_return_pct"] == pytest.approx(expected.total_return_pct)
        assert combination.metrics["num_trades"] == expected.num_trades
    returns = [c.metrics["total_return_pct"] for c in result.combinations]
    assert result.best == returns.index(max(returns))
    assert result.test is None and result.test_metrics is None


def test_a_combination_that_fails_validation_is_reported_not_raised():
    base = strategy_json(
        len(CLOSES), ENTRY, EXIT, stop_loss_pct=5, sizing={"type": "risk_pct", "value": 5}
    )
    _, candles = setup(CLOSES, ENTRY, EXIT)
    result = run_search(
        {
            "strategy": base,
            "ranges": {"stop_loss_pct": {"from": 4, "to": 6, "step": 1}},
            "metric": "total_return_pct",
        },
        candles,
        load_minutes=no_minutes,
    )

    first, second, third = result.combinations
    assert first.metrics is None and "needs leverage" in first.error
    assert second.error is None and third.error is None
    assert result.best in (1, 2)


def test_return_over_drawdown_ranks_and_handles_no_drawdown():
    base = strategy_json(len(CLOSES), ENTRY, EXIT)
    _, candles = setup(CLOSES, ENTRY, EXIT)
    result = run_search(
        {
            "strategy": base,
            "ranges": {"value 100 vs close": {"from": 100, "to": 150, "step": 50}},
            "metric": "return_over_drawdown",
        },
        candles,
        load_minutes=no_minutes,
    )

    traded, idle = result.combinations
    assert idle.metrics["num_trades"] == 0
    assert idle.metrics["return_over_drawdown"] is None  # no drawdown: ranked last
    m = traded.metrics
    assert m["return_over_drawdown"] == pytest.approx(
        m["total_return_pct"] / abs(m["max_drawdown_pct"])
    )
    assert result.best == 0


def test_train_part_picks_the_combination_and_the_test_part_runs_it_once():
    base = strategy_json(len(CLOSES), ENTRY, EXIT)
    _, candles = setup(CLOSES, ENTRY, EXIT)
    train_end = f"{day(4):%Y-%m-%d}"
    result = run_search(
        {
            "strategy": base,
            "ranges": {"value 90 vs close": {"from": 75, "to": 90, "step": 15}},
            "metric": "total_return_pct",
            "train_end": train_end,
        },
        candles,
        load_minutes=no_minutes,
    )

    assert result.train == (START.date(), day(4).date())
    assert result.test == (day(5).date(), day(7).date())
    best = result.combinations[result.best]

    def plain(start, end):
        strategy = strategy_with(base, result.parameters, best.params)
        strategy["start"], strategy["end"] = f"{start:%Y-%m-%d}", f"{end:%Y-%m-%d}"
        return run_backtest(parse_strategy(strategy), candles)

    assert best.metrics["total_return_pct"] == pytest.approx(plain(START, day(4)).total_return_pct)
    assert result.test_metrics["total_return_pct"] == pytest.approx(
        plain(day(5), day(7)).total_return_pct
    )


def test_1m_candles_are_loaded_once_for_the_whole_search():
    base = strategy_json(4, ABOVE_100, BELOW_90, stop_loss_pct=5, take_profit_pct=10)
    _, candles = setup([50, 110, 108, 108], ABOVE_100, BELOW_90)
    candles = with_bars(candles, BOTH)
    requests = []

    def load_minutes(symbol, timeframe, open_times):
        requests.append(list(open_times))
        return {day(2): minutes([(110, 122, 109)])}

    result = run_search(
        {
            "strategy": base,
            "ranges": {"stop_loss_pct": {"from": 5, "to": 8, "step": 1}},
            "metric": "total_return_pct",
        },
        candles,
        load_minutes=load_minutes,
    )

    assert requests == [[day(2)]]
    assert all(c.metrics["total_return_pct"] == pytest.approx(10) for c in result.combinations)
    assert result.data_sha256 != ""
