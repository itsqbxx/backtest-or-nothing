"""Tests for the SQLite run history, on a temporary database."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pandas as pd
import pytest

from backtester.data import candles_sha256
from backtester.storage import DB_SCHEMA_VERSION, MAX_LIST_LIMIT, RunStore, StorageError

STRATEGY = {"schema_version": 1, "asset": "SOLUSDT"}
SUMMARY = {"total_return_pct": 364.17, "num_trades": 15}
RESULT = {"total_return_pct": 364.17, "equity": [100000.0, 100500.0]}
NOW = datetime(2026, 10, 27, 12, 0, tzinfo=UTC)


def ok_run(store: RunStore, **overrides) -> int:
    fields = dict(
        status="ok",
        approved=True,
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
    assert (run.status, run.approved, run.engine_version) == ("ok", True, "1.0.0")
    assert run.input_text == "Kupuj SOL, gdy SMA 15 jest powyżej SMA 30."
    assert (run.strategy, run.summary, run.result) == (STRATEGY, SUMMARY, RESULT)
    assert run.data_sha256 == "ab" * 32
    assert run.error is None


def test_failed_run_has_an_error_and_no_result(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run_id = store.add(status="error", approved=True, engine_version="1.0.0",
                       strategy=STRATEGY, error="Binance unreachable", now=NOW)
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
        ({"approved": 1}, "approved must be True or False"),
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


def test_database_from_a_newer_program_is_refused(tmp_path):
    path = tmp_path / "runs.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    message = f"schema version 99 is newer than this program's {DB_SCHEMA_VERSION}"
    with pytest.raises(StorageError, match=message):
        RunStore(path)


def test_unapproved_run_can_be_approved_once_or_twice(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run_id = ok_run(store, approved=False)
    assert store.get(run_id).approved is False
    assert store.list()[0].approved is False

    assert store.approve(run_id) is True
    assert store.get(run_id).approved is True
    assert store.approve(run_id) is True  # harmless
    assert store.approve(999) is False


def test_failed_run_cannot_be_approved(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run_id = store.add(status="error", approved=False, engine_version="1.0.0",
                       strategy=STRATEGY, error="Binance unreachable", now=NOW)
    with pytest.raises(StorageError, match="failed and cannot be approved"):
        store.approve(run_id)
    assert store.get(run_id).approved is False


# The table exactly as version 1 (Stage 3A) created it, with one run in it.
V1_TABLE = """
CREATE TABLE runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'error')),
    engine_version TEXT NOT NULL,
    input_text TEXT,
    strategy_json TEXT NOT NULL,
    summary_json TEXT,
    result_json TEXT,
    data_sha256 TEXT,
    error TEXT
)
"""


def test_version_1_database_is_migrated_and_old_runs_count_as_approved(tmp_path):
    path = tmp_path / "runs.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute(V1_TABLE)
    conn.execute(
        "INSERT INTO runs (created_at, status, engine_version, input_text, strategy_json, "
        "summary_json, result_json, data_sha256) VALUES (?, 'ok', '1.0.0', 'tekst', ?, ?, ?, ?)",
        (NOW.isoformat(), '{"asset": "SOLUSDT"}', '{"num_trades": 15}', '{"x": 1}', "ab" * 32),
    )
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()

    store = RunStore(path)
    old = store.get(1)
    assert (old.approved, old.input_text, old.strategy, old.result) == (
        True, "tekst", {"asset": "SOLUSDT"}, {"x": 1}
    )
    new_id = ok_run(store, approved=False)
    assert store.get(new_id).approved is False
    version = sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0]
    assert version == DB_SCHEMA_VERSION


def test_new_and_migrated_databases_have_the_same_schema(tmp_path):
    fresh = tmp_path / "fresh.sqlite3"
    RunStore(fresh)
    migrated = tmp_path / "migrated.sqlite3"
    conn = sqlite3.connect(migrated)
    conn.execute(V1_TABLE)
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()
    RunStore(migrated)

    def schema(path):
        conn = sqlite3.connect(path)
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        tables = [row[0] for row in rows]
        return {table: conn.execute(f"PRAGMA table_info({table})").fetchall() for table in tables}

    assert schema(fresh) == schema(migrated)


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


SPEC = {"strategy": {"asset": "SOLUSDT"}, "ranges": {}, "metric": "total_return_pct"}


def test_search_goes_from_queued_to_done(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    search_id = store.add_search(spec=SPEC, total=30, engine_version="1.2.0", now=NOW)
    queued = store.get_search(search_id)
    assert (queued.status, queued.done, queued.total, queued.spec) == ("queued", 0, 30, SPEC)
    assert queued.created_at == NOW

    store.start_search(search_id)
    store.search_progress(search_id, 12)
    assert (store.get_search(search_id).status, store.get_search(search_id).done) == (
        "running", 12
    )
    store.finish_search(search_id, {"best": 1}, {"combinations": []}, "ab" * 32)

    done = store.get_search(search_id)
    assert (done.status, done.done, done.summary, done.result) == (
        "done", 30, {"best": 1}, {"combinations": []}
    )
    assert done.data_sha256 == "ab" * 32
    (listed,) = store.list_searches()
    assert (listed.id, listed.summary) == (search_id, {"best": 1})
    assert not hasattr(listed, "result")
    assert store.count_searches() == 1


def test_search_steps_need_the_right_state(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    search_id = store.add_search(spec=SPEC, total=1, engine_version="1.2.0")
    with pytest.raises(StorageError, match="is not running"):
        store.search_progress(search_id, 1)
    store.fail_search(search_id, "Binance is unavailable")
    assert store.get_search(search_id).status == "error"
    with pytest.raises(StorageError, match="is not queued"):
        store.start_search(search_id)
    with pytest.raises(StorageError, match="does not exist"):
        store.start_search(999)
    assert store.get_search(999) is None


def test_unfinished_searches_are_interrupted(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    queued = store.add_search(spec=SPEC, total=1, engine_version="1.2.0")
    running = store.add_search(spec=SPEC, total=1, engine_version="1.2.0")
    finished = store.add_search(spec=SPEC, total=1, engine_version="1.2.0")
    store.start_search(running)
    store.start_search(finished)
    store.finish_search(finished, {}, {}, "ab" * 32)

    assert store.interrupt_searches() == 2
    assert [store.get_search(i).status for i in (queued, running, finished)] == [
        "interrupted", "interrupted", "done"
    ]
    assert "server stopped" in store.get_search(queued).error
