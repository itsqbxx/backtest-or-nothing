"""Offline tests for backtester.data, against a fake Binance klines endpoint."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import httpx
import pandas as pd
import pytest

from backtester.data import COLUMNS, DataError, find_gaps, load_candles, load_minute_candles

DAY = pd.Timedelta(days=1)
MINUTE = pd.Timedelta(minutes=1)


def ts(value: str) -> pd.Timestamp:
    return pd.Timestamp(value, tz="UTC")


def ms(value: str) -> int:
    return ts(value).value // 1_000_000


class FakeBinance:
    """Serves synthetic klines like GET /api/v3/klines, including the candle still forming.

    The close of the i-th candle after ``first_open`` is 100 + i.
    """

    def __init__(
        self, first_open: str, now: str, step: pd.Timedelta = DAY, missing: tuple[str, ...] = ()
    ):
        self.now = ts(now)
        step_ms = step.value // 1_000_000
        skipped = {ms(value) for value in missing}
        self.klines = []
        open_ms, i = ms(first_open), 0
        while open_ms <= ms(now):
            if open_ms not in skipped:
                close = 100.0 + i
                self.klines.append(
                    [
                        open_ms,
                        f"{close - 0.5:.8f}",
                        f"{close + 1:.8f}",
                        f"{close - 1:.8f}",
                        f"{close:.8f}",
                        "10.00000000",
                        open_ms + step_ms - 1,
                        "0",
                        0,
                        "0",
                        "0",
                        "0",
                    ]
                )
            open_ms += step_ms
            i += 1
        self.requests: list[httpx.URL] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.url)
        params = request.url.params
        start, end, limit = int(params["startTime"]), int(params["endTime"]), int(params["limit"])
        page = [k for k in self.klines if start <= k[0] <= end][:limit]
        return httpx.Response(200, json=page)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def offline_client() -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected HTTP request: {request.url}")

    return httpx.Client(transport=httpx.MockTransport(handler))


def load(
    fake: FakeBinance,
    cache_dir: Path,
    start: str,
    end: str,
    warmup_bars: int = 0,
    timeframe: str = "1d",
    client: httpx.Client | None = None,
    allow_gaps: bool = False,
) -> pd.DataFrame:
    with client or fake.client() as http:
        return load_candles(
            "TESTUSDT",
            timeframe,
            date.fromisoformat(start),
            date.fromisoformat(end),
            warmup_bars,
            cache_dir=cache_dir,
            client=http,
            now=fake.now,
            allow_gaps=allow_gaps,
        )


def test_returns_warmup_and_window_in_expected_format(tmp_path):
    fake = FakeBinance("2020-01-01", now="2021-06-01 12:00")
    candles = load(fake, tmp_path, "2021-01-01", "2021-01-31", warmup_bars=10)

    assert list(candles.columns) == COLUMNS
    assert all(dtype == "float64" for dtype in candles.dtypes)
    assert candles.index.name == "open_time"
    assert str(candles.index.tz) == "UTC"
    assert len(candles) == 41
    assert candles.index[0] == ts("2020-12-22")
    assert candles.index[-1] == ts("2021-01-31")
    assert (candles.index < ts("2021-01-01")).sum() == 10
    # 2020 is a leap year: 2021-01-01 is the 366th candle after 2020-01-01.
    assert candles.loc[ts("2021-01-01"), "close"] == 466.0


def test_end_is_inclusive_for_intraday_timeframes(tmp_path):
    fake = FakeBinance("2020-12-01", now="2021-02-01", step=pd.Timedelta(hours=4))
    candles = load(fake, tmp_path, "2021-01-01", "2021-01-02", timeframe="4h")

    assert len(candles) == 12
    assert candles.index[0] == ts("2021-01-01 00:00")
    assert candles.index[-1] == ts("2021-01-02 20:00")


def test_paginates_by_1000_candles(tmp_path):
    fake = FakeBinance("2015-01-01", now="2021-06-01 12:00")
    candles = load(fake, tmp_path, "2018-01-01", "2021-01-01", warmup_bars=300)

    expected = pd.date_range(ts("2018-01-01") - 300 * DAY, ts("2021-01-01"), freq="1D")
    assert len(candles) == len(expected) == 1397
    assert (candles.index == expected).all()
    assert len(fake.requests) == 2
    assert all(url.params["limit"] == "1000" for url in fake.requests)
    first_start = int(fake.requests[0].params["startTime"])
    assert int(fake.requests[1].params["startTime"]) == first_start + 1000 * 86_400_000


def test_rejects_end_candle_that_is_not_closed(tmp_path):
    fake = FakeBinance("2020-01-01", now="2021-01-31 12:00")
    with pytest.raises(DataError, match="not closed yet"):
        load(fake, tmp_path, "2021-01-01", "2021-01-31")
    assert fake.requests == []


def test_accepts_end_candle_that_closed_exactly_now(tmp_path):
    fake = FakeBinance("2020-01-01", now="2021-02-01 00:00")
    candles = load(fake, tmp_path, "2021-01-01", "2021-01-31")
    assert candles.index[-1] == ts("2021-01-31")


def test_drops_candle_still_forming(tmp_path):
    fake = FakeBinance("2020-01-01", now="2021-01-31 12:00")

    def handler_ignoring_end_time(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        page = [k for k in fake.klines if k[0] >= int(params["startTime"])]
        return httpx.Response(200, json=page[: int(params["limit"])])

    client = httpx.Client(transport=httpx.MockTransport(handler_ignoring_end_time))
    load(fake, tmp_path, "2021-01-01", "2021-01-30", client=client)
    cached = pd.read_parquet(tmp_path / "TESTUSDT_1d.parquet")
    assert cached.index[-1] == ts("2021-01-30")


def test_second_call_is_served_from_cache(tmp_path):
    fake = FakeBinance("2020-01-01", now="2021-06-01 12:00")
    first = load(fake, tmp_path, "2021-01-01", "2021-01-31", warmup_bars=10)
    assert (tmp_path / "TESTUSDT_1d.parquet").exists()

    second = load(
        fake, tmp_path, "2021-01-01", "2021-01-31", warmup_bars=10, client=offline_client()
    )
    pd.testing.assert_frame_equal(first, second)


def test_cache_downloads_only_missing_ranges(tmp_path):
    fake = FakeBinance("2020-01-01", now="2021-06-01 12:00")
    load(fake, tmp_path, "2021-01-01", "2021-01-31")

    fake.requests.clear()
    extended = load(fake, tmp_path, "2021-01-01", "2021-02-28", warmup_bars=10)
    starts = sorted(int(url.params["startTime"]) for url in fake.requests)
    assert starts == [ms("2020-12-22"), ms("2021-02-01")]

    fresh = load(fake, tmp_path / "fresh", "2021-01-01", "2021-02-28", warmup_bars=10)
    pd.testing.assert_frame_equal(extended, fresh)


def test_not_enough_history_for_warmup(tmp_path):
    fake = FakeBinance("2021-01-01", now="2021-06-01 12:00")
    with pytest.raises(DataError, match="only 4 candles before 2021-01-05"):
        load(fake, tmp_path, "2021-01-05", "2021-01-31", warmup_bars=10)


def test_start_before_first_available_candle(tmp_path):
    fake = FakeBinance("2021-01-10", now="2021-06-01 12:00")
    with pytest.raises(DataError, match="first available candle is 2021-01-10"):
        load(fake, tmp_path, "2021-01-05", "2021-01-31")


def test_missing_candle_is_an_error(tmp_path):
    fake = FakeBinance("2020-01-01", now="2021-06-01 12:00", missing=("2021-01-15",))
    with pytest.raises(DataError, match="2021-01-14 00:00 UTC -> 2021-01-16 00:00 UTC"):
        load(fake, tmp_path, "2021-01-01", "2021-01-31")


def test_allow_gaps_returns_candles_around_a_gap(tmp_path):
    fake = FakeBinance("2020-01-01", now="2021-06-01 12:00", missing=("2021-01-15", "2021-01-16"))
    candles = load(fake, tmp_path, "2021-01-01", "2021-01-31", allow_gaps=True)

    assert len(candles) == 29
    assert find_gaps(candles, "1d") == [(ts("2021-01-14"), ts("2021-01-17"))]


def test_allow_gaps_reaches_further_back_for_the_warmup(tmp_path):
    missing = ("2020-12-25", "2020-12-26", "2020-12-27")
    fake = FakeBinance("2020-01-01", now="2021-06-01 12:00", missing=missing)
    candles = load(fake, tmp_path, "2021-01-01", "2021-01-31", warmup_bars=10, allow_gaps=True)

    assert (candles.index < ts("2021-01-01")).sum() == 10
    assert candles.index[0] == ts("2020-12-19")
    assert len(find_gaps(candles, "1d")) == 1


def test_allow_gaps_still_needs_the_first_window_candle(tmp_path):
    fake = FakeBinance("2020-01-01", now="2021-06-01 12:00", missing=("2021-01-01",))
    with pytest.raises(DataError, match="first window candle 2021-01-01 00:00 UTC is missing"):
        load(fake, tmp_path, "2021-01-01", "2021-01-31", warmup_bars=3, allow_gaps=True)


def test_allow_gaps_still_needs_enough_history(tmp_path):
    fake = FakeBinance("2021-01-01", now="2021-06-01 12:00")
    with pytest.raises(DataError, match="only 4 candles before 2021-01-05"):
        load(fake, tmp_path, "2021-01-05", "2021-01-31", warmup_bars=10, allow_gaps=True)


@pytest.mark.parametrize(
    ("timeframe", "minutes"),
    [("15m", 15), ("30m", 30), ("2h", 120), ("6h", 360), ("8h", 480), ("12h", 720)],
)
def test_new_intraday_timeframes_cover_whole_days(tmp_path, timeframe, minutes):
    step = pd.Timedelta(minutes=minutes)
    fake = FakeBinance("2020-12-25", now="2021-01-10", step=step)
    candles = load(fake, tmp_path, "2021-01-01", "2021-01-02", warmup_bars=5, timeframe=timeframe)

    assert len(candles) == 5 + 2 * 24 * 60 // minutes
    assert candles.index[5] == ts("2021-01-01 00:00")
    assert candles.index[-1] == ts("2021-01-03") - step


def test_binance_error_is_reported(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol."})

    fake = FakeBinance("2020-01-01", now="2021-06-01 12:00")
    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(DataError, match="HTTP 400: Invalid symbol"):
        load(fake, tmp_path, "2021-01-01", "2021-01-31", client=client)


@pytest.mark.parametrize(
    ("kwargs", "error", "message"),
    [
        ({"timeframe": "1w"}, ValueError, "allowed: 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d"),
        ({"symbol": "btcusdt"}, ValueError, "upper-case"),
        ({"start": date(2021, 2, 1)}, ValueError, "after end"),
        ({"warmup_bars": -1}, ValueError, "non-negative"),
        ({"start": datetime(2021, 1, 1, 12)}, TypeError, "datetime.date"),
        ({"end": "2021-01-31"}, TypeError, "datetime.date"),
    ],
)
def test_invalid_arguments(tmp_path, kwargs, error, message):
    args = {
        "symbol": "TESTUSDT",
        "timeframe": "1d",
        "start": date(2021, 1, 1),
        "end": date(2021, 1, 31),
        "warmup_bars": 0,
    }
    args.update(kwargs)
    with offline_client() as client, pytest.raises(error, match=message):
        load_candles(**args, cache_dir=tmp_path, client=client, now=ts("2021-06-01"))


def load_minutes(fake: FakeBinance, timeframe: str, *open_times: str) -> dict:
    with fake.client() as http:
        return load_minute_candles(
            "TESTUSDT", timeframe, [ts(value) for value in open_times], client=http, now=fake.now
        )


def test_minute_candles_cover_each_requested_candle(tmp_path):
    fake = FakeBinance("2021-01-01", now="2021-01-03", step=MINUTE)
    minutes = load_minutes(fake, "4h", "2021-01-01 08:00", "2021-01-01 00:00")

    assert list(minutes) == [ts("2021-01-01 00:00"), ts("2021-01-01 08:00")]
    frame = minutes[ts("2021-01-01 08:00")]
    assert list(frame.columns) == COLUMNS
    assert len(frame) == 240
    assert frame.index[0] == ts("2021-01-01 08:00")
    assert frame.index[-1] == ts("2021-01-01 11:59")
    assert all(url.params["interval"] == "1m" for url in fake.requests)


def test_minute_candles_of_a_day_take_two_pages(tmp_path):
    fake = FakeBinance("2021-01-01", now="2021-01-03", step=MINUTE)
    minutes = load_minutes(fake, "1d", "2021-01-01")

    assert len(minutes[ts("2021-01-01")]) == 1440
    assert len(fake.requests) == 2


def test_minute_candles_skip_minutes_binance_never_produced(tmp_path):
    fake = FakeBinance("2021-01-01", now="2021-01-02", step=MINUTE, missing=("2021-01-01 00:07",))
    frame = load_minutes(fake, "15m", "2021-01-01 00:00")[ts("2021-01-01 00:00")]

    assert len(frame) == 14
    assert ts("2021-01-01 00:07") not in frame.index


def test_minute_candles_need_at_least_one_minute(tmp_path):
    fake = FakeBinance("2021-01-01 01:00", now="2021-01-02", step=MINUTE)
    with pytest.raises(DataError, match="no candles inside the 1h candle 2021-01-01 00:00"):
        load_minutes(fake, "1h", "2021-01-01 00:00")


def test_minute_candles_need_a_closed_candle(tmp_path):
    fake = FakeBinance("2021-01-01", now="2021-01-01 03:00", step=MINUTE)
    with pytest.raises(DataError, match="not closed yet"):
        load_minutes(fake, "4h", "2021-01-01 00:00")


@pytest.mark.parametrize(
    ("timeframe", "open_time", "message"),
    [
        ("1w", ts("2021-01-01"), "allowed: 15m"),
        ("1m", ts("2021-01-01"), "allowed: 15m"),
        ("4h", ts("2021-01-01 02:00"), "not a UTC open time of a 4h candle"),
        ("4h", pd.Timestamp("2021-01-01"), "not a UTC open time"),
    ],
)
def test_minute_candles_invalid_arguments(timeframe, open_time, message):
    with offline_client() as client, pytest.raises(ValueError, match=message):
        load_minute_candles("TESTUSDT", timeframe, [open_time], client=client, now=ts("2021-06-01"))
