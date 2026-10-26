"""Performance metrics computed from an equity curve and candle closes.

Pure functions only: no network, no AI, no file I/O.
See docs/engine-rules.md for the exact definitions. All results are in percent.
"""

from __future__ import annotations

import pandas as pd


def total_return_pct(final_equity: float, initial_capital: float) -> float:
    """Final equity / initial capital − 1."""
    return (final_equity / initial_capital - 1.0) * 100.0


def max_drawdown_pct(equity: pd.Series) -> float:
    """Lowest value of equity / running peak − 1 over every close; 0 or negative."""
    drawdown = equity / equity.cummax() - 1.0
    return float(drawdown.min()) * 100.0


def buy_and_hold_pct(close: pd.Series) -> float:
    """Last close / first close − 1, without costs."""
    return (float(close.iloc[-1]) / float(close.iloc[0]) - 1.0) * 100.0
