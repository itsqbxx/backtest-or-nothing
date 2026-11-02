"""Strategies to ask DeepSeek for search proposals, with what usable proposals must satisfy.

Shared by the offline tests on recorded answers (tests/fixtures/deepseek_suggest/) and the
``llm`` tests that call the real API. The checks are about usefulness, not exact values:
the model may pick other ranges from one run to the next.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from backtester import search
from backtester.engine import WARMUP_BARS
from backtester.suggest import MAX_SUGGESTIONS, MIN_SUGGESTIONS, Suggestion


def _strategy(**fields) -> dict:
    return {
        "schema_version": 1,
        "direction": "long",
        "sizing": {"type": "equity_pct", "value": 100},
        "stop_loss_pct": None,
        "take_profit_pct": None,
        "costs": {"fee_pct": 0.05, "slippage_pct": 0.02},
        "initial_capital": 100000,
        **fields,
    }


def _ind(name: str, period: int | None = None) -> dict:
    return {"ind": name} if period is None else {"ind": name, "period": period}


@dataclass(frozen=True)
class Case:
    name: str
    strategy: dict
    language: str
    extra_checks: tuple[Callable[[tuple[Suggestion, ...]], None], ...] = field(default=())

    def check(self, suggestions: tuple[Suggestion, ...]) -> None:
        assert MIN_SUGGESTIONS <= len(suggestions) <= MAX_SUGGESTIONS, len(suggestions)
        assert len({s.name for s in suggestions}) == len(suggestions), "names repeat"
        assert len({repr(s.spec) for s in suggestions}) == len(suggestions), "proposals repeat"
        known = {p.id: p for p in search.find_parameters(self.strategy)}
        for s in suggestions:
            assert s.errors == (), (s.name, s.errors)
            assert s.reason, s.name
            for id_, range_spec in s.spec["ranges"].items():
                assert id_ in known, (s.name, id_)
                if known[id_].kind == "period":
                    assert 1 <= range_spec["from"] and range_spec["to"] <= WARMUP_BARS, (
                        s.name,
                        id_,
                        range_spec,
                    )
        assert any("train_end" in s.spec or "walk_forward" in s.spec for s in suggestions), (
            "no proposal checks the result on data the choice did not see"
        )
        for extra in self.extra_checks:
            extra(suggestions)


def _varies_a_level(suggestions: tuple[Suggestion, ...]) -> None:
    levels = ("stop_loss_pct", "take_profit_pct")
    assert any(any(id_ in levels for id_ in s.spec["ranges"]) for s in suggestions), (
        "no proposal varies the stop loss or the take profit"
    )


def _thresholds_stay_in_0_100(suggestions: tuple[Suggestion, ...]) -> None:
    for s in suggestions:
        for id_, range_spec in s.spec["ranges"].items():
            if id_.endswith("vs rsi(14)"):
                assert 0 < range_spec["from"] and range_spec["to"] < 100, (s.name, range_spec)


CASES = (
    Case(
        "sol_sma_1d_pl",
        _strategy(
            asset="SOLUSDT",
            timeframe="1d",
            start="2023-10-24",
            end="2026-10-23",
            entry=[{"left": _ind("sma", 15), "op": "above", "right": _ind("sma", 30)}],
            exit=[{"left": _ind("sma", 15), "op": "below", "right": _ind("sma", 30)}],
        ),
        "pl",
    ),
    Case(
        "btc_rsi_4h_pl",
        _strategy(
            asset="BTCUSDT",
            timeframe="4h",
            start="2024-01-01",
            end="2026-10-01",
            entry=[{"left": _ind("rsi", 14), "op": "crosses_above", "right": {"value": 30}}],
            exit=[{"left": _ind("rsi", 14), "op": "crosses_above", "right": {"value": 70}}],
            sizing={"type": "risk_pct", "value": 1},
            stop_loss_pct=3,
            take_profit_pct=6,
        ),
        "pl",
        (_varies_a_level, _thresholds_stay_in_0_100),
    ),
    Case(
        "eth_ema_15m_en",
        _strategy(
            asset="ETHUSDT",
            timeframe="15m",
            start="2025-06-01",
            end="2026-10-01",
            entry=[{"left": _ind("close"), "op": "crosses_above", "right": _ind("ema", 50)}],
            exit=[{"left": _ind("close"), "op": "crosses_below", "right": _ind("ema", 50)}],
            stop_loss_pct=1.5,
            take_profit_pct=3,
        ),
        "en",
        (_varies_a_level,),
    ),
)
