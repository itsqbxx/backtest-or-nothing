"""Tests for the Polish read-back (backtester.describe)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from backtester import schema
from backtester.cli import main
from backtester.describe import (
    DIRECTION_NAMES,
    OPERATOR_NAMES,
    TIMEFRAME_NAMES,
    _number,
    describe,
)
from backtester.schema import parse_strategy

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
BASE = json.loads((EXAMPLES / "sol_sma15_sma30.json").read_text(encoding="utf-8"))


def describe_with(**changes) -> str:
    data = copy.deepcopy(BASE)
    data.update(changes)
    return describe(parse_strategy(data))


def lines_with(prefix: str, **changes) -> list[str]:
    return [line for line in describe_with(**changes).splitlines() if line.startswith(prefix)]


def cond(left: dict, op: str, right: dict) -> dict:
    return {"left": left, "op": op, "right": right}


SMA15, SMA30 = {"ind": "sma", "period": 15}, {"ind": "sma", "period": 30}
RSI14 = {"ind": "rsi", "period": 14}


def test_sol_example():
    strategy = parse_strategy((EXAMPLES / "sol_sma15_sma30.json").read_text(encoding="utf-8"))
    assert describe(strategy) == (
        "SOLUSDT, świece dzienne, od 24.10.2023 do 23.10.2026, tylko pozycje długie.\n"
        "Wejście: gdy zacznie być spełnione: SMA(15) powyżej SMA(30).\n"
        "Wyjście: gdy SMA(15) poniżej SMA(30).\n"
        "Wielkość pozycji: 100% kapitału. Kapitał początkowy: 100 000.\n"
        "Koszty: prowizja 0,05% + poślizg 0,02% od każdej transakcji.\n"
        "Stop loss: brak. Take profit: brak."
    )


def test_btc_example():
    strategy = parse_strategy((EXAMPLES / "btc_ema50_stop5.json").read_text(encoding="utf-8"))
    assert describe(strategy) == (
        "BTCUSDT, świece dzienne, od 24.10.2023 do 23.10.2026, tylko pozycje długie.\n"
        "Wejście: gdy zacznie być spełnione: cena zamknięcia powyżej EMA(50).\n"
        "Wyjście: tylko przez stop loss 5%.\n"
        "Wielkość pozycji: ryzyko 1% kapitału na transakcję (pozycja 20% kapitału przy stopie "
        "5%). Kapitał początkowy: 100 000.\n"
        "Koszty: prowizja 0,05% + poślizg 0,02% od każdej transakcji.\n"
        "Stop loss: 5% poniżej ceny wejścia. Take profit: brak."
    )


@pytest.mark.parametrize(
    ("op", "text"),
    [
        ("above", "powyżej"),
        ("below", "poniżej"),
        ("crosses_above", "przecina od dołu"),
        ("crosses_below", "przecina od góry"),
    ],
)
def test_operators(op, text):
    assert lines_with("Wyjście", exit=[cond(SMA15, op, SMA30)]) == [
        f"Wyjście: gdy SMA(15) {text} SMA(30)."
    ]


@pytest.mark.parametrize(
    ("operand", "text"),
    [
        ({"ind": "close"}, "cena zamknięcia"),
        ({"ind": "ema", "period": 50}, "EMA(50)"),
        (RSI14, "RSI(14)"),
        ({"value": 30}, "30"),
        ({"value": 0.5}, "0,5"),
        ({"value": 33922.73}, "33 922,73"),
    ],
)
def test_operands(operand, text):
    assert lines_with("Wyjście", exit=[cond(operand, "below", SMA30)]) == [
        f"Wyjście: gdy {text} poniżej SMA(30)."
    ]


def test_several_entry_conditions_must_turn_true_together():
    entry = [cond(SMA15, "above", SMA30), cond(RSI14, "below", {"value": 70})]
    assert lines_with("Wejście", entry=entry) == [
        "Wejście: gdy zaczną być spełnione wszystkie warunki naraz: "
        "SMA(15) powyżej SMA(30); RSI(14) poniżej 70."
    ]


def test_any_exit_condition_is_enough():
    exit = [cond(SMA15, "below", SMA30), cond(RSI14, "above", {"value": 80})]
    assert lines_with("Wyjście", exit=exit) == [
        "Wyjście: gdy spełniony jest którykolwiek warunek: "
        "SMA(15) poniżej SMA(30); RSI(14) powyżej 80."
    ]


def test_stop_loss_and_take_profit():
    text = describe_with(stop_loss_pct=5, take_profit_pct=12.5)
    assert text.splitlines()[-1] == (
        "Stop loss: 5% poniżej ceny wejścia. Take profit: 12,5% powyżej ceny wejścia."
    )


def test_exit_only_through_stop_loss_and_take_profit():
    assert lines_with("Wyjście", exit=[], stop_loss_pct=5, take_profit_pct=10) == [
        "Wyjście: tylko przez stop loss 5% albo take profit 10%."
    ]


def test_partial_equity_sizing_and_capital():
    text = describe_with(sizing={"type": "equity_pct", "value": 25}, initial_capital=2500.5)
    assert "Wielkość pozycji: 25% kapitału. Kapitał początkowy: 2 500,5." in text


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (100000, "100 000"),
        (1234567.25, "1 234 567,25"),
        (0.05, "0,05"),
        (0.1 + 0.2, "0,3"),
        (-5, "-5"),
        (999, "999"),
    ],
)
def test_polish_number_format(value, text):
    assert _number(value) == text


@pytest.mark.parametrize(
    ("timeframe", "text"),
    [
        ("15m", "świece 15-minutowe"),
        ("1h", "świece godzinowe"),
        ("4h", "świece 4-godzinne"),
        ("12h", "świece 12-godzinne"),
    ],
)
def test_intraday_timeframes(timeframe, text):
    first = describe_with(timeframe=timeframe, start="2026-01-01").splitlines()[0]
    assert first == f"SOLUSDT, {text}, od 01.01.2026 do 23.10.2026, tylko pozycje długie."


def test_every_allowed_name_has_a_polish_description():
    assert set(schema.TIMEFRAMES) <= set(TIMEFRAME_NAMES)
    assert set(schema.DIRECTIONS) <= set(DIRECTION_NAMES)
    assert set(schema.OPERATORS) == set(OPERATOR_NAMES)


def test_cli_describe(capsys):
    path = EXAMPLES / "sol_sma15_sma30.json"
    assert main(["describe", str(path)]) == 0
    expected = describe(parse_strategy(path.read_text(encoding="utf-8")))
    assert capsys.readouterr().out == expected + "\n"


def test_cli_describe_invalid_strategy(tmp_path, capsys):
    data = copy.deepcopy(BASE)
    data["entry"] = []
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(data), encoding="utf-8")

    assert main(["describe", str(path)]) == 2
    assert "entry must contain at least one condition" in capsys.readouterr().err
