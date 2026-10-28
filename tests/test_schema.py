"""Tests for strategy validation (backtester.schema)."""

from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from backtester.data import TIMEFRAMES as TIMEFRAMES_DATA
from backtester.schema import CANDLES_PER_DAY, StrategyValidationError, parse_strategy

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
BASE = json.loads((EXAMPLES / "sol_sma15_sma30.json").read_text(encoding="utf-8"))


def errors_for(mutate) -> list[str]:
    data = copy.deepcopy(BASE)
    mutate(data)
    with pytest.raises(StrategyValidationError) as excinfo:
        parse_strategy(data)
    return excinfo.value.errors


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.json")), ids=lambda p: p.name)
def test_examples_are_valid(path):
    parse_strategy(path.read_text(encoding="utf-8"))


def test_parsed_values():
    strategy = parse_strategy(json.dumps(BASE))
    assert strategy.start == date(2023, 10, 24)
    assert strategy.end == date(2026, 10, 23)
    assert strategy.entry[0].left.ind == "sma"
    assert strategy.entry[0].left.period == 15
    assert strategy.entry[0].op == "above"
    assert strategy.sizing.type == "equity_pct"
    assert strategy.stop_loss_pct is None


def test_accepts_dict_and_constant_operand():
    data = copy.deepcopy(BASE)
    data["entry"] = [{"left": {"ind": "rsi", "period": 14}, "op": "below", "right": {"value": 30}}]
    strategy = parse_strategy(data)
    assert strategy.entry[0].right.value == 30.0


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (
            lambda d: d["entry"][0]["left"].update(ind="wma"),
            "entry[0].left.ind: unknown indicator 'wma'; allowed: close, sma, ema, rsi",
        ),
        (
            lambda d: d["exit"][0].update(op="crosses"),
            "exit[0].op: unknown operator 'crosses'; "
            "allowed: above, below, crosses_above, crosses_below",
        ),
        (
            lambda d: d.update(sizing={"type": "kelly", "value": 1}),
            "sizing.type: unknown sizing type 'kelly'; allowed: equity_pct, risk_pct",
        ),
        (
            lambda d: d.update(timeframe="1w"),
            "timeframe: unsupported timeframe '1w'; allowed: 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d",
        ),
        (
            lambda d: d.update(direction="short"),
            "direction: unsupported direction 'short'; allowed: long",
        ),
    ],
)
def test_unknown_names_list_allowed_ones(mutate, expected):
    assert errors_for(mutate) == [expected]


@pytest.mark.parametrize("period", [0, -3])
def test_period_must_be_at_least_1(period):
    errors = errors_for(lambda d: d["entry"][0]["left"].update(period=period))
    assert errors == ["entry[0].left.period: Input should be greater than or equal to 1"]


@pytest.mark.parametrize("period", ["15", 15.0, 15.5, True])
def test_period_must_be_an_integer(period):
    errors = errors_for(lambda d: d["entry"][0]["left"].update(period=period))
    assert errors == ["entry[0].left.period: Input should be a valid integer"]


@pytest.mark.parametrize(
    ("operand", "message"),
    [
        ({"ind": "sma"}, "'sma' requires 'period'"),
        ({"ind": "close", "period": 5}, "'close' takes no 'period'"),
        ({"value": 5, "period": 5}, "a constant 'value' takes no 'period'"),
        ({"ind": "close", "value": 5}, "exactly one of 'ind' or 'value'"),
        ({}, "exactly one of 'ind' or 'value'"),
    ],
)
def test_operand_shape(operand, message):
    errors = errors_for(lambda d: d["entry"][0].update(left=operand))
    assert len(errors) == 1
    assert errors[0].startswith("entry[0].left: ")
    assert message in errors[0]


def test_start_must_be_before_end():
    errors = errors_for(lambda d: d.update(start="2026-10-23"))
    assert errors == ["start 2026-10-23 must be before end 2026-10-23"]


def test_window_candle_limit():
    # 2023-10-24 .. 2026-10-23 is 1096 days: 26 304 hourly candles, 105 216 of 15 minutes.
    assert parse_strategy({**BASE, "timeframe": "1h"}).timeframe == "1h"
    errors = errors_for(lambda d: d.update(timeframe="15m"))
    assert errors == [
        "the window holds 105216 15m candles, more than the maximum 50000; "
        "shorten the window or use a longer timeframe"
    ]
    assert parse_strategy({**BASE, "timeframe": "15m", "start": "2025-06-01"}).timeframe == "15m"


def test_schema_and_loader_know_the_same_timeframes():
    for name, per_day in CANDLES_PER_DAY.items():
        assert TIMEFRAMES_DATA[name] * per_day == pd.Timedelta(days=1)
    assert list(CANDLES_PER_DAY) == list(TIMEFRAMES_DATA)


@pytest.mark.parametrize("value", ["2023-10-24T00:00", "24.10.2023", "2023-02-30", 20231024])
def test_dates_must_be_iso_days(value):
    errors = errors_for(lambda d: d.update(start=value))
    assert len(errors) == 1
    assert errors[0].startswith("start: ")


def test_entry_must_not_be_empty():
    assert errors_for(lambda d: d.update(entry=[])) == [
        "entry must contain at least one condition"
    ]


def test_exit_may_be_empty_only_with_stop_loss():
    assert errors_for(lambda d: d.update(exit=[])) == [
        "exit must contain at least one condition unless stop_loss_pct is set"
    ]
    data = copy.deepcopy(BASE)
    data.update(exit=[], stop_loss_pct=5)
    assert parse_strategy(data).exit == []


def test_risk_pct_requires_stop_loss():
    errors = errors_for(lambda d: d.update(sizing={"type": "risk_pct", "value": 1}))
    assert errors == ["sizing type 'risk_pct' requires stop_loss_pct"]


def test_every_field_is_required():
    assert errors_for(lambda d: d.pop("take_profit_pct")) == ["take_profit_pct: Field required"]


def test_unknown_fields_are_rejected():
    errors = errors_for(lambda d: d["costs"].update(commission=0.1))
    assert errors == ["costs.commission: Extra inputs are not permitted"]


@pytest.mark.parametrize(
    ("mutate", "field"),
    [
        (lambda d: d["sizing"].update(value=150), "sizing"),
        (lambda d: d["sizing"].update(value=0), "sizing.value"),
        (lambda d: d["costs"].update(fee_pct=-0.1), "costs.fee_pct"),
        (lambda d: d.update(initial_capital=0), "initial_capital"),
        (lambda d: d.update(initial_capital=True), "initial_capital"),
        (lambda d: d.update(stop_loss_pct=100), "stop_loss_pct"),
        (lambda d: d.update(take_profit_pct=-1), "take_profit_pct"),
        (lambda d: d.update(asset="solusdt"), "asset"),
        (lambda d: d.update(schema_version=2), "schema_version"),
    ],
)
def test_range_checks(mutate, field):
    errors = errors_for(mutate)
    assert len(errors) == 1
    assert errors[0].startswith(f"{field}: ")


def test_reports_all_problems_at_once():
    def mutate(d):
        d["entry"][0]["left"]["ind"] = "wma"
        d["costs"]["fee_pct"] = -1
        d.pop("asset")

    assert len(errors_for(mutate)) == 3


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{not json", "invalid JSON"),
        ('{"schema_version": 1, "schema_version": 1}', "duplicate key 'schema_version'"),
        ('{"initial_capital": NaN}', "NaN is not a valid number"),
        ("[1, 2]", "must be a JSON object"),
    ],
)
def test_invalid_json(text, message):
    with pytest.raises(StrategyValidationError, match=message):
        parse_strategy(text)
