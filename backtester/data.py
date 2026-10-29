"""Candle data from the Binance public REST API, cached as Parquet in data/.

Besides ``translate.py`` (DeepSeek), this is the only module in the package that uses the
network.
"""

from __future__ import annotations

import hashlib
import os
import re
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

BINANCE_KLINES_URL = "https://api.binance.com/api/v3/klines"
PAGE_LIMIT = 1000  # maximum number of klines Binance returns per request
HTTP_TIMEOUT_S = 30.0

# Supported candle intervals (Binance interval names) and their length. Every one divides a
# UTC day, so a window of whole days always starts and ends on a candle boundary.
TIMEFRAMES: dict[str, pd.Timedelta] = {
    "15m": pd.Timedelta(minutes=15),
    "30m": pd.Timedelta(minutes=30),
    "1h": pd.Timedelta(hours=1),
    "2h": pd.Timedelta(hours=2),
    "4h": pd.Timedelta(hours=4),
    "6h": pd.Timedelta(hours=6),
    "8h": pd.Timedelta(hours=8),
    "12h": pd.Timedelta(hours=12),
    "1d": pd.Timedelta(days=1),
}
# Interval of the candles that decide which level a trade reached first when one candle
# reached both its stop loss and its take profit (engine rule 19).
MINUTE_INTERVAL = "1m"
_STEPS = {MINUTE_INTERVAL: pd.Timedelta(minutes=1), **TIMEFRAMES}
# With allow_gaps, how far back load_candles may reach for warmup candles lost in gaps.
MAX_WARMUP_EXTENSIONS = 5

COLUMNS = ["open", "high", "low", "close", "volume"]
DEFAULT_CACHE_DIR = Path("data")

_SYMBOL_RE = re.compile(r"[A-Z0-9]{2,20}")


class DataError(Exception):
    """Candles are missing, incomplete or could not be downloaded."""


class BinanceError(DataError):
    """The Binance API answered with an error (as opposed to a problem with the request)."""


def load_candles(
    symbol: str,
    timeframe: str,
    start: date,
    end: date,
    warmup_bars: int = 0,
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    client: httpx.Client | None = None,
    now: datetime | None = None,
    allow_gaps: bool = False,
) -> pd.DataFrame:
    """Return closed candles: ``warmup_bars`` candles before ``start`` plus start..end inclusive.

    The window holds every candle whose open time falls on a UTC day from ``start`` through
    ``end``. Index: candle open time (UTC), named ``open_time``. Columns: open, high, low,
    close, volume (float64).

    Candles come from ``cache_dir/<SYMBOL>_<timeframe>.parquet``; only the part missing from
    the cache is downloaded. ``client`` and ``now`` exist for tests.

    Raises ``DataError`` instead of returning fewer candles than requested: when the last
    candle is not closed yet, when there is not enough history for the warmup, or when a
    candle is missing. With ``allow_gaps`` a candle Binance never produced (an exchange
    outage) is not an error: the candles around it are returned as they are, still exactly
    ``warmup_bars`` of them before ``start``, and ``find_gaps`` lists the gaps. The first
    and the last candle of the window must exist in either case.
    """
    step = _validate_args(symbol, timeframe, start, end, warmup_bars)
    now_ts = pd.Timestamp(now if now is not None else datetime.now(UTC))
    if now_ts.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    window_start = pd.Timestamp(start).tz_localize("UTC")
    first = window_start - warmup_bars * step
    last = pd.Timestamp(end).tz_localize("UTC") + pd.Timedelta(days=1) - step
    if last + step > now_ts:
        raise DataError(
            f"{symbol} {timeframe}: candle {_fmt(last)} is not closed yet "
            f"(closes at {_fmt(last + step)}); choose an earlier end date"
        )

    path = Path(cache_dir) / f"{symbol}_{timeframe}.parquet"
    cached = pd.read_parquet(path) if path.exists() else _empty_frame()
    found = -1
    for _ in range(MAX_WARMUP_EXTENSIONS + 1):
        cached = _fill_cache(cached, path, first, last, step, symbol, timeframe, now_ts, client)
        before_start = int((cached.loc[first:last].index < window_start).sum())
        if not allow_gaps or before_start >= warmup_bars or before_start == found:
            break  # done, or nothing older exists (the listing date)
        found = before_start
        # Gaps ate some warmup candles: reach further back for the ones still missing.
        first -= (warmup_bars - before_start) * step

    if (
        allow_gaps
        and not cached.empty
        and cached.index[0] < window_start
        and window_start not in cached.index
    ):
        raise DataError(
            f"{symbol} {timeframe}: the first window candle {_fmt(window_start)} is missing"
        )
    candles = cached.loc[first:last]
    if allow_gaps:
        # Keep exactly warmup_bars candles before the start (an extension may overshoot).
        start_pos = int(candles.index.searchsorted(window_start))
        candles = candles.iloc[max(start_pos - warmup_bars, 0) :]
    _check_complete(
        candles, symbol, timeframe, step, window_start, first, last, warmup_bars, allow_gaps
    )
    return candles.copy()


def load_minute_candles(
    symbol: str,
    timeframe: str,
    open_times: list[pd.Timestamp],
    *,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> dict[pd.Timestamp, pd.DataFrame]:
    """The 1m candles inside each ``timeframe`` candle that opens at one of ``open_times``.

    Meant for the few candles in which a trade reached both of its levels, so they are
    downloaded every time and not cached (the cache of a symbol never has holes; these
    candles are scattered). Returns {open time: candles in the format of ``load_candles``},
    oldest first. Minutes Binance never produced (no trades) are absent. Raises ``DataError``
    when a candle is not closed yet or Binance has no 1m candles inside it.
    """
    if not isinstance(symbol, str) or not _SYMBOL_RE.fullmatch(symbol):
        raise ValueError(
            f"symbol must be upper-case letters and digits, e.g. 'BTCUSDT'; got {symbol!r}"
        )
    if timeframe not in TIMEFRAMES:
        raise ValueError(f"unknown timeframe {timeframe!r}; allowed: {', '.join(TIMEFRAMES)}")
    step = TIMEFRAMES[timeframe]
    now_ts = pd.Timestamp(now if now is not None else datetime.now(UTC))
    if now_ts.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    starts = sorted({pd.Timestamp(value) for value in open_times})
    for start in starts:
        if start.tzinfo is None or start != start.floor(step):
            raise ValueError(f"{start} is not a UTC open time of a {timeframe} candle")
        if start + step > now_ts:
            raise DataError(f"{symbol} {timeframe}: candle {_fmt(start)} is not closed yet")

    def fetch_all(http: httpx.Client) -> dict[pd.Timestamp, pd.DataFrame]:
        last_minute = step - _STEPS[MINUTE_INTERVAL]
        return {
            start: _fetch(http, symbol, MINUTE_INTERVAL, start, start + last_minute, now_ts)
            for start in starts
        }

    if client is not None:
        minutes = fetch_all(client)
    else:
        with httpx.Client(timeout=HTTP_TIMEOUT_S) as own_client:
            minutes = fetch_all(own_client)
    for start, frame in minutes.items():
        if frame.empty:
            raise DataError(
                f"{symbol} {MINUTE_INTERVAL}: Binance has no candles inside the {timeframe} "
                f"candle {_fmt(start)}"
            )
    return minutes


def find_gaps(candles: pd.DataFrame, timeframe: str) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """Missing stretches as (last candle before, first candle after) pairs, oldest first."""
    step = TIMEFRAMES[timeframe]
    index = candles.index
    return [(index[i], index[i + 1]) for i in np.flatnonzero((index[1:] - index[:-1]) != step)]


def _fill_cache(
    cached: pd.DataFrame,
    path: Path,
    first: pd.Timestamp,
    last: pd.Timestamp,
    step: pd.Timedelta,
    symbol: str,
    timeframe: str,
    now: pd.Timestamp,
    client: httpx.Client | None,
) -> pd.DataFrame:
    """Download what the cache lacks for first..last and save the merged cache."""
    missing = _missing_ranges(cached, first, last, step)
    if missing:
        downloaded = _download(missing, symbol, timeframe, now, client)
        if any(not frame.empty for frame in downloaded):
            cached = _merge(cached, downloaded, symbol, timeframe)
            _save(cached, path)
    return cached


def candles_sha256(candles: pd.DataFrame) -> str:
    """SHA-256 of the open times and OHLCV values, to record exactly which data a run used.

    Computed from raw int64 / float64 bytes, so it does not depend on the pandas version.
    """
    digest = hashlib.sha256()
    digest.update(candles.index.as_unit("ns").asi8.astype("<i8").tobytes())
    digest.update(candles[COLUMNS].to_numpy(dtype="<f8").tobytes())
    return digest.hexdigest()


def _validate_args(
    symbol: str, timeframe: str, start: date, end: date, warmup_bars: int
) -> pd.Timedelta:
    if not isinstance(symbol, str) or not _SYMBOL_RE.fullmatch(symbol):
        raise ValueError(
            f"symbol must be upper-case letters and digits, e.g. 'BTCUSDT'; got {symbol!r}"
        )
    if timeframe not in TIMEFRAMES:
        raise ValueError(f"unknown timeframe {timeframe!r}; allowed: {', '.join(TIMEFRAMES)}")
    for name, value in (("start", start), ("end", end)):
        # datetime is a subclass of date; reject it so a time of day is never silently dropped.
        if isinstance(value, datetime) or not isinstance(value, date):
            raise TypeError(f"{name} must be a datetime.date, got {type(value).__name__}")
    if start > end:
        raise ValueError(f"start {start} is after end {end}")
    if isinstance(warmup_bars, bool) or not isinstance(warmup_bars, int) or warmup_bars < 0:
        raise ValueError(f"warmup_bars must be a non-negative integer, got {warmup_bars!r}")
    return TIMEFRAMES[timeframe]


def _missing_ranges(
    cached: pd.DataFrame, first: pd.Timestamp, last: pd.Timestamp, step: pd.Timedelta
) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """Ranges of open times to download so the cache covers first..last without holes."""
    if cached.empty:
        return [(first, last)]
    ranges = []
    if first < cached.index[0]:
        ranges.append((first, cached.index[0] - step))
    if last > cached.index[-1]:
        ranges.append((cached.index[-1] + step, last))
    return ranges


def _download(
    ranges: list[tuple[pd.Timestamp, pd.Timestamp]],
    symbol: str,
    timeframe: str,
    now: pd.Timestamp,
    client: httpx.Client | None,
) -> list[pd.DataFrame]:
    if client is not None:
        return [_fetch(client, symbol, timeframe, a, b, now) for a, b in ranges]
    with httpx.Client(timeout=HTTP_TIMEOUT_S) as own_client:
        return [_fetch(own_client, symbol, timeframe, a, b, now) for a, b in ranges]


def _fetch(
    client: httpx.Client,
    symbol: str,
    timeframe: str,
    first: pd.Timestamp,
    last: pd.Timestamp,
    now: pd.Timestamp,
) -> pd.DataFrame:
    """Download candles with open time in first..last, PAGE_LIMIT per request."""
    step_ms = _ms(_STEPS[timeframe])
    cursor = _ms(first)
    end_ms = _ms(last) + step_ms - 1  # close time of the last wanted candle
    rows: list[list] = []
    while cursor <= end_ms:
        response = client.get(
            BINANCE_KLINES_URL,
            params={
                "symbol": symbol,
                "interval": timeframe,
                "startTime": cursor,
                "endTime": end_ms,
                "limit": PAGE_LIMIT,
            },
        )
        if response.status_code != 200:
            raise BinanceError(
                f"Binance API error for {symbol} {timeframe}: "
                f"HTTP {response.status_code}: {_error_detail(response)}"
            )
        page = response.json()
        rows.extend(page)
        if len(page) < PAGE_LIMIT:
            break
        cursor = int(page[-1][0]) + step_ms

    # Kline field 6 is the close time; a candle still forming has its close time in the future.
    now_ms = _ms(now)
    return _to_frame([row for row in rows if int(row[6]) < now_ms])


def _to_frame(rows: list[list]) -> pd.DataFrame:
    if not rows:
        return _empty_frame()
    raw = pd.DataFrame([row[:6] for row in rows], columns=["open_time", *COLUMNS])
    frame = raw[COLUMNS].astype("float64")
    frame.index = pd.DatetimeIndex(
        pd.to_datetime(raw["open_time"].astype("int64"), unit="ms", utc=True), name="open_time"
    )
    return frame


def _empty_frame() -> pd.DataFrame:
    index = pd.DatetimeIndex([], tz="UTC", name="open_time")
    return pd.DataFrame({column: pd.Series(dtype="float64") for column in COLUMNS}, index=index)


def _merge(
    cached: pd.DataFrame, downloaded: list[pd.DataFrame], symbol: str, timeframe: str
) -> pd.DataFrame:
    frames = [frame for frame in [cached, *downloaded] if not frame.empty]
    merged = pd.concat(frames).sort_index()
    if merged.index.has_duplicates:
        raise DataError(f"{symbol} {timeframe}: duplicate candles after merging with the cache")
    return merged


def _save(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    frame.to_parquet(tmp_path)
    os.replace(tmp_path, path)


def _check_complete(
    candles: pd.DataFrame,
    symbol: str,
    timeframe: str,
    step: pd.Timedelta,
    window_start: pd.Timestamp,
    first: pd.Timestamp,
    last: pd.Timestamp,
    warmup_bars: int,
    allow_gaps: bool,
) -> None:
    label = f"{symbol} {timeframe}"
    if candles.empty or candles.index[-1] < last:
        raise DataError(f"{label}: Binance has no candles up to {_fmt(last)}")
    if candles.index[0] > window_start:
        raise DataError(
            f"{label}: first available candle is {_fmt(candles.index[0])}, "
            f"after the start {_fmt(window_start)}"
        )
    available = int((candles.index < window_start).sum())
    if available < warmup_bars or (not allow_gaps and candles.index[0] > first):
        raise DataError(
            f"{label}: only {available} candles before {_fmt(window_start)} available, "
            f"warmup_bars={warmup_bars} requested"
        )
    if allow_gaps:
        return
    gaps = np.flatnonzero((candles.index[1:] - candles.index[:-1]) != step)
    if gaps.size:
        shown = ", ".join(
            f"{_fmt(candles.index[i])} -> {_fmt(candles.index[i + 1])}" for i in gaps[:3]
        )
        raise DataError(f"{label}: missing candles in {gaps.size} place(s): {shown}")


def _error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text
    if isinstance(payload, dict) and "msg" in payload:
        return str(payload["msg"])
    return response.text


def _ms(value: pd.Timestamp | pd.Timedelta) -> int:
    return int(value.value // 1_000_000)


def _fmt(ts: pd.Timestamp) -> str:
    return f"{ts:%Y-%m-%d %H:%M} UTC"
