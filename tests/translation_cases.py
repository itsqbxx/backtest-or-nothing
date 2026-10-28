"""Strategy texts with what a correct translation must contain.

Shared by the offline tests on recorded DeepSeek answers (tests/fixtures/deepseek/) and the
``llm`` tests that call the real API. The checks are about meaning, not exact wording: the
model may phrase assumptions differently from one run to the next.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from backtester.schema import parse_strategy
from backtester.translate import Translation


def sma(period: int) -> dict:
    return {"ind": "sma", "period": period}


@dataclass(frozen=True)
class Case:
    name: str
    text: str
    check: Callable[[Translation], None]


def _check_sol(result: Translation) -> None:
    draft = result.draft
    assert draft["asset"] == "SOLUSDT"
    assert draft["entry"] == [{"left": sma(15), "op": "above", "right": sma(30)}]
    assert draft["exit"] == [{"left": sma(15), "op": "below", "right": sma(30)}]
    assert result.unsupported == ()
    # The text names no interval, dates, sizing, costs or capital.
    for field in ("timeframe", "start", "end", "sizing", "costs", "initial_capital"):
        assert field in result.missing


def _check_macd(result: Translation) -> None:
    assert result.unsupported, "MACD must be reported as unsupported"
    assert all(
        condition["left"].get("ind") != "macd" for condition in result.draft.get("entry", [])
    )


def _check_relative_dates(result: Translation) -> None:
    assert result.draft["asset"] == "BTCUSDT"
    assert "start" in result.missing
    assert "end" in result.missing
    assert result.unsupported, "a relative period must be reported as unsupported"


def _check_full_english(result: Translation) -> None:
    assert result.missing == ()
    assert result.unsupported == ()
    strategy = parse_strategy(result.draft)
    assert strategy.asset == "ETHUSDT"
    assert (strategy.timeframe, strategy.direction) == ("1d", "long")
    assert (str(strategy.start), str(strategy.end)) == ("2024-01-01", "2025-12-31")
    rsi = {"ind": "rsi", "period": 14}
    assert result.draft["entry"] == [{"left": rsi, "op": "crosses_above", "right": {"value": 30}}]
    assert result.draft["exit"] == [{"left": rsi, "op": "crosses_above", "right": {"value": 70}}]
    assert (strategy.sizing.type, strategy.sizing.value) == ("equity_pct", 50)
    assert strategy.stop_loss_pct is None
    assert strategy.take_profit_pct is None
    assert (strategy.costs.fee_pct, strategy.costs.slippage_pct) == (0.1, 0.05)
    assert strategy.initial_capital == 10000


def _check_stops_and_risk(result: Translation) -> None:
    draft = result.draft
    assert draft["asset"] == "BTCUSDT"
    assert draft["timeframe"] == "4h"
    ema = {"ind": "ema", "period": 50}
    assert draft["entry"] == [{"left": {"ind": "close"}, "op": "crosses_above", "right": ema}]
    assert draft["exit"] == []
    assert (draft["stop_loss_pct"], draft["take_profit_pct"]) == (3, 9)
    assert draft["sizing"] == {"type": "risk_pct", "value": 1}
    assert result.unsupported == ()


def _check_trailing_stop_and_weekly(result: Translation) -> None:
    assert len(result.unsupported) >= 2, "a weekly interval and a trailing stop are unsupported"
    # Neither may be approximated by a supported value.
    assert "timeframe" in result.missing
    assert result.draft.get("stop_loss_pct") is None


CASES = [
    Case(
        "sol_sma_pl",
        "Kupuj SOL, gdy SMA 15 jest powyżej SMA 30, sprzedawaj, gdy jest poniżej.",
        _check_sol,
    ),
    Case(
        "macd_pl",
        "Kupuj BTC, gdy MACD przetnie od dołu swoją linię sygnału, sprzedawaj, gdy przetnie ją "
        "od góry.",
        _check_macd,
    ),
    Case(
        "relative_dates_pl",
        "Testuj BTC przez ostatnie 3 lata: kupuj, gdy cena zamknięcia jest powyżej EMA 200, "
        "sprzedawaj, gdy jest poniżej.",
        _check_relative_dates,
    ),
    Case(
        "full_en",
        "Trade ETHUSDT on daily candles from 2024-01-01 to 2025-12-31, long only. Buy when "
        "RSI 14 crosses above 30, sell when RSI 14 crosses above 70. Use 50% of equity, no stop "
        "loss, no take profit, fee 0.1%, slippage 0.05%, starting capital 10000.",
        _check_full_english,
    ),
    Case(
        "stops_risk_pl",
        "Kupuj BTC na świecach 4-godzinnych, gdy cena zamknięcia przetnie od dołu EMA 50. "
        "Stop loss 3%, take profit 9%, ryzykuj 1% kapitału na transakcję.",
        _check_stops_and_risk,
    ),
    Case(
        "trailing_weekly_pl",
        "Kupuj ETH na świecach tygodniowych, gdy RSI 14 spadnie poniżej 30, sprzedawaj, gdy "
        "wzrośnie powyżej 70. Użyj trailing stopa 5%.",
        _check_trailing_stop_and_weekly,
    ),
]
