"""Tests for indicator definitions, against values computed by hand."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backtester.indicators import ema, indicator, rsi, sma


def series(*values: float) -> pd.Series:
    return pd.Series(values, dtype="float64")


def assert_values(actual: pd.Series, expected: list[float]) -> None:
    np.testing.assert_allclose(actual.to_numpy(), np.array(expected), rtol=0, atol=1e-12)


def test_sma():
    assert_values(sma(series(1, 2, 3, 4, 5), 3), [np.nan, np.nan, 2.0, 3.0, 4.0])


def test_ema_is_pandas_ewm_span_adjust_false():
    # span 3 -> alpha 0.5, seeded with the first close: 1, 1.5, 2.25, 3.125, 4.0625.
    assert_values(ema(series(1, 2, 3, 4, 5), 3), [np.nan, np.nan, 2.25, 3.125, 4.0625])


def test_rsi_wilder():
    # Changes: +1, +1, -1, +1. Alpha 1/2:
    # avg gain 1, 1, 0.5, 0.75; avg loss 0, 0, 0.5, 0.25 -> RSI -, 100, 50, 75.
    assert_values(rsi(series(1, 2, 3, 2, 3), 2), [np.nan, np.nan, 100.0, 50.0, 75.0])


def test_rsi_of_flat_series_is_100():
    assert_values(rsi(series(5, 5, 5, 5), 2), [np.nan, np.nan, 100.0, 100.0])


def test_rsi_stays_within_0_and_100():
    rng = np.random.default_rng(0)
    close = pd.Series(100 + rng.normal(0, 1, 500).cumsum())
    values = rsi(close, 14).dropna()
    assert len(values) == 500 - 14
    assert values.between(0, 100).all()


def test_indicator_dispatch():
    close = series(1, 2, 3, 4, 5)
    assert indicator("close", None, close) is close
    assert_values(indicator("sma", 2, close), [np.nan, 1.5, 2.5, 3.5, 4.5])


@pytest.mark.parametrize(
    ("name", "period", "message"),
    [
        ("wma", 3, "unknown indicator 'wma'"),
        ("close", 3, "takes no period"),
        ("ema", None, "requires a period"),
    ],
)
def test_indicator_rejects_bad_arguments(name, period, message):
    with pytest.raises(ValueError, match=message):
        indicator(name, period, series(1, 2, 3))
