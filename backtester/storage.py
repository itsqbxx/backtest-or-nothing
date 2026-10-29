"""Run history in SQLite: every backtest the API runs, with what is needed to reproduce it.

The same database holds the parameter searches (table ``searches``): their spec, progress
and result, from queued to done.

A run stores the input text (if any), the strategy JSON, the result, the SHA-256 of the
candles used, the engine version and whether the user approved the strategy (a run made
right after a translation is stored unapproved until the user confirms the read-back). Each
call opens its own connection, so one ``RunStore`` can be shared by the threads of the web
server.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path("data") / "runs.sqlite3"
STATUSES = ("ok", "error")
MAX_LIST_LIMIT = 100
# Stored in PRAGMA user_version. An older database is migrated step by step; a newer one is
# refused, not guessed at.
DB_SCHEMA_VERSION = 3

# Version 1. A new database is created like this and then migrated, so new and migrated
# databases always have the same schema.
_CREATE_V1 = """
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
# The statement that brings the database from version n - 1 to version n.
_MIGRATIONS = {
    # Every run stored before version 2 was started with the approval button, so existing
    # rows are approved. New rows always pass ``approved`` explicitly (RunStore.add).
    2: "ALTER TABLE runs ADD COLUMN approved INTEGER NOT NULL DEFAULT 1 "
       "CHECK (approved IN (0, 1))",
    3: """
CREATE TABLE searches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN ('queued', 'running', 'done', 'error', 'interrupted')),
    engine_version TEXT NOT NULL,
    spec_json TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL,
    summary_json TEXT,
    result_json TEXT,
    data_sha256 TEXT,
    error TEXT
)
""",
}
# queued -> running -> done | error; a search that was queued or running when the server
# stopped is marked interrupted at the next start.
SEARCH_STATUSES = ("queued", "running", "done", "error", "interrupted")
_SEARCH_COLUMNS = (
    "id, created_at, status, engine_version, spec_json, done, total, summary_json, error"
)
_SUMMARY_COLUMNS = (
    "id, created_at, status, approved, engine_version, input_text, strategy_json, "
    "summary_json, error"
)


class StorageError(Exception):
    """The run database is unusable or a run is invalid."""


@dataclass(frozen=True)
class RunSummary:
    """A run without its full result, as listed in the history."""

    id: int
    created_at: datetime
    status: str
    approved: bool  # False: stored right after a translation, not yet confirmed by the user
    engine_version: str
    input_text: str | None
    strategy: dict[str, Any]
    summary: dict[str, Any] | None  # headline metrics; None for a failed run
    error: str | None


@dataclass(frozen=True)
class Run(RunSummary):
    result: dict[str, Any] | None
    data_sha256: str | None


@dataclass(frozen=True)
class SearchSummary:
    """A parameter search without its full result, as listed in the history."""

    id: int
    created_at: datetime
    status: str
    engine_version: str
    spec: dict[str, Any]
    done: int  # combinations finished so far
    total: int
    summary: dict[str, Any] | None  # the best combination; None until done
    error: str | None


@dataclass(frozen=True)
class Search(SearchSummary):
    result: dict[str, Any] | None
    data_sha256: str | None


class RunStore:
    def __init__(self, path: Path = DEFAULT_DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            # Python's sqlite3 does not open a transaction before DDL by itself; without this
            # a failed migration could leave the schema changed but the version not.
            conn.execute("BEGIN IMMEDIATE")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > DB_SCHEMA_VERSION:
                raise StorageError(
                    f"{self.path}: database schema version {version} is newer than this "
                    f"program's {DB_SCHEMA_VERSION}"
                )
            if version == 0:
                conn.execute(_CREATE_V1)
                version = 1
            for target in range(version + 1, DB_SCHEMA_VERSION + 1):
                conn.execute(_MIGRATIONS[target])
            conn.execute(f"PRAGMA user_version = {DB_SCHEMA_VERSION}")

    def add(
        self,
        *,
        status: str,
        approved: bool,
        engine_version: str,
        strategy: dict[str, Any],
        input_text: str | None = None,
        summary: dict[str, Any] | None = None,
        result: dict[str, Any] | None = None,
        data_sha256: str | None = None,
        error: str | None = None,
        now: datetime | None = None,
    ) -> int:
        """Store a run and return its id.

        A successful run ("ok") needs ``summary``, ``result`` and ``data_sha256``; a failed run
        ("error") needs ``error`` and has no result. ``approved`` has no default: the caller
        always states whether the user confirmed the strategy.
        """
        if status not in STATUSES:
            raise StorageError(f"unknown status {status!r}; allowed: {', '.join(STATUSES)}")
        if not isinstance(approved, bool):
            raise StorageError(f"approved must be True or False, got {approved!r}")
        if status == "ok" and (summary is None or result is None or data_sha256 is None):
            raise StorageError("a successful run needs summary, result and data_sha256")
        if status == "error" and (not error or result is not None):
            raise StorageError("a failed run needs an error message and no result")
        created_at = now if now is not None else datetime.now(UTC)
        if created_at.tzinfo is None:
            raise StorageError("now must be timezone-aware")
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO runs (created_at, status, approved, engine_version, input_text, "
                "strategy_json, summary_json, result_json, data_sha256, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    created_at.astimezone(UTC).isoformat(),
                    status,
                    int(approved),
                    engine_version,
                    input_text,
                    _dumps(strategy),
                    _dumps(summary),
                    _dumps(result),
                    data_sha256,
                    error,
                ),
            )
            return int(cursor.lastrowid)

    def get(self, run_id: int) -> Run | None:
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT {_SUMMARY_COLUMNS}, result_json, data_sha256 FROM runs WHERE id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        return Run(*_summary_fields(row[:9]), result=_loads(row[9]), data_sha256=row[10])

    def approve(self, run_id: int) -> bool:
        """Mark a successful run as approved; False if there is no such run.

        Approving twice is harmless. A failed run cannot be approved: there is no result to
        stand behind.
        """
        with self._connect() as conn:
            row = conn.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return False
            if row[0] != "ok":
                raise StorageError(f"run {run_id} failed and cannot be approved")
            conn.execute("UPDATE runs SET approved = 1 WHERE id = ?", (run_id,))
            return True

    def list(self, limit: int = 20, offset: int = 0) -> list[RunSummary]:
        """Runs, newest first."""
        if not 1 <= limit <= MAX_LIST_LIMIT:
            raise StorageError(f"limit must be between 1 and {MAX_LIST_LIMIT}, got {limit}")
        if offset < 0:
            raise StorageError(f"offset must not be negative, got {offset}")
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_SUMMARY_COLUMNS} FROM runs ORDER BY id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [RunSummary(*_summary_fields(row)) for row in rows]

    def count(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0])

    def add_search(
        self,
        *,
        spec: dict[str, Any],
        total: int,
        engine_version: str,
        now: datetime | None = None,
    ) -> int:
        """Store a queued search and return its id."""
        created_at = now if now is not None else datetime.now(UTC)
        if created_at.tzinfo is None:
            raise StorageError("now must be timezone-aware")
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO searches (created_at, status, engine_version, spec_json, total) "
                "VALUES (?, 'queued', ?, ?, ?)",
                (created_at.astimezone(UTC).isoformat(), engine_version, _dumps(spec), total),
            )
            return int(cursor.lastrowid)

    def start_search(self, search_id: int) -> None:
        self._set_search(search_id, "status = 'running'", (), expected=("queued",))

    def search_progress(self, search_id: int, done: int) -> None:
        self._set_search(search_id, "done = ?", (done,), expected=("running",))

    def finish_search(
        self, search_id: int, summary: dict[str, Any], result: dict[str, Any], data_sha256: str
    ) -> None:
        self._set_search(
            search_id,
            "status = 'done', done = total, summary_json = ?, result_json = ?, data_sha256 = ?",
            (_dumps(summary), _dumps(result), data_sha256),
            expected=("running",),
        )

    def fail_search(self, search_id: int, error: str) -> None:
        if not error:
            raise StorageError("a failed search needs an error message")
        self._set_search(
            search_id, "status = 'error', error = ?", (error,), expected=("queued", "running")
        )

    def interrupt_searches(self) -> int:
        """Mark searches left queued or running (the server stopped) as interrupted."""
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE searches SET status = 'interrupted', "
                "error = 'the server stopped before the search finished' "
                "WHERE status IN ('queued', 'running')"
            )
            return cursor.rowcount

    def get_search(self, search_id: int) -> Search | None:
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT {_SEARCH_COLUMNS}, result_json, data_sha256 FROM searches WHERE id = ?",
                (search_id,),
            ).fetchone()
        if row is None:
            return None
        return Search(*_search_fields(row[:9]), result=_loads(row[9]), data_sha256=row[10])

    def list_searches(self, limit: int = 20, offset: int = 0) -> list[SearchSummary]:
        """Searches, newest first."""
        if not 1 <= limit <= MAX_LIST_LIMIT:
            raise StorageError(f"limit must be between 1 and {MAX_LIST_LIMIT}, got {limit}")
        if offset < 0:
            raise StorageError(f"offset must not be negative, got {offset}")
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_SEARCH_COLUMNS} FROM searches ORDER BY id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [SearchSummary(*_search_fields(row)) for row in rows]

    def count_searches(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM searches").fetchone()[0])

    def _set_search(
        self, search_id: int, assignments: str, values: tuple, *, expected: tuple[str, ...]
    ) -> None:
        """Update a search that is in one of the ``expected`` states, or raise."""
        placeholders = ", ".join("?" for _ in expected)
        with self._connect() as conn:
            cursor = conn.execute(
                f"UPDATE searches SET {assignments} WHERE id = ? AND status IN ({placeholders})",
                (*values, search_id, *expected),
            )
            if cursor.rowcount != 1:
                raise StorageError(
                    f"search {search_id} does not exist or is not {' or '.join(expected)}"
                )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """A connection that commits on success, rolls back on error and is always closed."""
        conn = sqlite3.connect(self.path)
        try:
            with conn:
                yield conn
        finally:
            conn.close()


def _summary_fields(row: tuple) -> tuple:
    run_id, created_at, status, approved, engine_version, input_text, strategy, summary, error = (
        row
    )
    return (
        run_id,
        datetime.fromisoformat(created_at),
        status,
        bool(approved),
        engine_version,
        input_text,
        json.loads(strategy),
        _loads(summary),
        error,
    )


def _search_fields(row: tuple) -> tuple:
    search_id, created_at, status, engine_version, spec, done, total, summary, error = row
    return (
        search_id,
        datetime.fromisoformat(created_at),
        status,
        engine_version,
        json.loads(spec),
        done,
        total,
        _loads(summary),
        error,
    )


def _dumps(value: dict[str, Any] | None) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False, allow_nan=False)


def _loads(value: str | None) -> dict[str, Any] | None:
    return None if value is None else json.loads(value)
