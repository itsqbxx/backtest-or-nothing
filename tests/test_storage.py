"""Tests for the SQLite run history, on a temporary database."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pandas as pd
import pytest

from backtester.data import candles_sha256
from backtester.storage import MAX_LIST_LIMIT, RunStore, StorageError

STRATEGY = {"schema_version": 1, "asset": "SOLUSDT"}
SUMMARY = {"total_return_pct": 364.17, "num_trades": 15}
RESULT = {"total_return_pct": 364.17, "equity": [100000.0, 100500.0]}
NOW = datetime(2026, 10, 27, 12, 0, tzinfo=UTC)


def ok_run(store: RunStore, **overrides) -> int:
    fields = dict(
        status="ok",
        engine_version="1.0.0",
        strategy=STRATEGY,
        input_text="Kupuj SOL, gdy SMA 15 jest powyżej SMA 30.",
        summary=SUMMARY,
        result=RESULT,
        data_sha256="ab" * 32,
        now=NOW,
    )
    fields.update(overrides)
    return store.add(**fields)


def test_stores_and_reads_back_a_run(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run_id = ok_run(store)

    run = store.get(run_id)
    assert run.id == run_id
    assert run.created_at == NOW
    assert (run.status, run.engine_version) == ("ok", "1.0.0")
    assert run.input_text == "Kupuj SOL, gdy SMA 15 jest powyżej SMA 30."
    assert (run.strategy, run.summary, run.result) == (STRATEGY, SUMMARY, RESULT)
    assert run.data_sha256 == "ab" * 32
    assert run.error is None


def test_failed_run_has_an_error_and_no_result(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run_id = store.add(status="error", engine_version="1.0.0", strategy=STRATEGY,
                       error="Binance unreachable", now=NOW)
    run = store.get(run_id)
    assert (run.status, run.error, run.result, run.summary) == (
        "error", "Binance unreachable", None, None
    )


def test_history_survives_reopening(tmp_path):
    path = tmp_path / "runs.sqlite3"
    run_id = ok_run(RunStore(path))
    assert RunStore(path).get(run_id).strategy == STRATEGY


def test_list_is_newest_first_with_paging(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    ids = [ok_run(store, input_text=f"run {i}") for i in range(5)]

    assert [run.id for run in store.list(limit=2)] == [ids[4], ids[3]]
    assert [run.id for run in store.list(limit=2, offset=2)] == [ids[2], ids[1]]
    assert store.list(limit=10, offset=5) == []
    assert store.count() == 5
    listed = store.list(limit=1)[0]
    assert listed.summary == SUMMARY
    assert not hasattr(listed, "result")  # the list does not load full results


def test_unknown_run(tmp_path):
    assert RunStore(tmp_path / "runs.sqlite3").get(42) is None


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"status": "done"}, "unknown status 'done'; allowed: ok, error"),
        ({"result": None}, "needs summary, result and data_sha256"),
        ({"data_sha256": None}, "needs summary, result and data_sha256"),
        ({"status": "error"}, "needs an error message and no result"),
        ({"now": datetime(2026, 10, 27)}, "timezone-aware"),
    ],
)
def test_invalid_runs_are_rejected(tmp_path, overrides, message):
    store = RunStore(tmp_path / "runs.sqlite3")
    with pytest.raises(StorageError, match=message):
        ok_run(store, **overrides)
    assert store.count() == 0


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (MAX_LIST_LIMIT + 1, 0), (10, -1)])
def test_invalid_paging(tmp_path, limit, offset):
    with pytest.raises(StorageError):
        RunStore(tmp_path / "runs.sqlite3").list(limit=limit, offset=offset)


def test_nan_in_a_result_is_rejected(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    with pytest.raises(ValueError):
        ok_run(store, result={"x": float("nan")})
    assert store.count() == 0


def test_database_with_another_schema_version_is_refused(tmp_path):
    path = tmp_path / "runs.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    with pytest.raises(StorageError, match="schema version 99, expected 1"):
        RunStore(path)


def test_candles_sha256_changes_with_any_value():
    index = pd.DatetimeIndex(pd.date_range("2024-01-01", periods=3, freq="D", tz="UTC"),
                             name="open_time")
    candles = pd.DataFrame(
        {column: [1.0, 2.0, 3.0] for column in ("open", "high", "low", "close", "volume")},
        index=index,
    )
    digest = candles_sha256(candles)
    assert len(digest) == 64
    assert candles_sha256(candles.copy()) == digest
    changed = candles.copy()
    changed.iloc[1, 3] = 2.5
    assert candles_sha256(changed) != digest
    assert candles_sha256(candles.iloc[:2]) != digest
