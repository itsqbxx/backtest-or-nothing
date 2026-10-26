"""Indicator series computed from candle closes: close, sma, ema, rsi.

Pure functions only: no network, no AI, no file I/O.
See docs/engine-rules.md for the exact definitions.

Every indicator with a period is NaN until it has ``period`` observations, so an indicator
that does not have enough warmup history shows up as missing values instead of as a poorly
converged number.
"""

from __future__ import annotations

import pandas as pd

INDICATORS = ("close", "sma", "ema", "rsi")


def sma(close: pd.Series, period: int) -> pd.Series:
    """Simple moving average of the last ``period`` closes."""
    return close.rolling(window=period, min_periods=period).mean()


def ema(close: pd.Series, period: int) -> pd.Series:
    """Exponential moving average: pandas ``ewm(span=period, adjust=False)``."""
    return close.ewm(span=period, adjust=False, min_periods=period).mean()


def rsi(close: pd.Series, period: int) -> pd.Series:
    """Wilder's RSI: gains and losses smoothed with ``alpha = 1/period``.

    When the average loss is 0 the RSI is 100 (this includes a flat series).
    """
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    values = 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return values.mask(avg_loss == 0.0, 100.0)


_WITH_PERIOD = {"sma": sma, "ema": ema, "rsi": rsi}


def indicator(name: str, period: int | None, close: pd.Series) -> pd.Series:
    """Return the series of indicator ``name`` (one of INDICATORS) computed from ``close``."""
    if name == "close":
        if period is not None:
            raise ValueError("'close' takes no period")
        return close
    if name not in _WITH_PERIOD:
        raise ValueError(f"unknown indicator {name!r}; allowed: {', '.join(INDICATORS)}")
    if period is None or period < 1:
        raise ValueError(f"{name!r} requires a period >= 1, got {period!r}")
    return _WITH_PERIOD[name](close, period)
