"""Run history in SQLite: every backtest the API runs, with what is needed to reproduce it.

A run stores the input text (if any), the approved strategy JSON, the result, the SHA-256 of
the candles used and the engine version. Each call opens its own connection, so one
``RunStore`` can be shared by the threads of the web server.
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
# Stored in PRAGMA user_version; a database with another version is refused, not guessed at.
DB_SCHEMA_VERSION = 1

_CREATE = """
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
_SUMMARY_COLUMNS = (
    "id, created_at, status, engine_version, input_text, strategy_json, summary_json, error"
)


class StorageError(Exception):
    """The run database is unusable or a run is invalid."""


@dataclass(frozen=True)
class RunSummary:
    """A run without its full result, as listed in the history."""

    id: int
    created_at: datetime
    status: str
    engine_version: str
    input_text: str | None
    strategy: dict[str, Any]
    summary: dict[str, Any] | None  # headline metrics; None for a failed run
    error: str | None


@dataclass(frozen=True)
class Run(RunSummary):
    result: dict[str, Any] | None
    data_sha256: str | None


class RunStore:
    def __init__(self, path: Path = DEFAULT_DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                conn.execute(_CREATE)
                conn.execute(f"PRAGMA user_version = {DB_SCHEMA_VERSION}")
            elif version != DB_SCHEMA_VERSION:
                raise StorageError(
                    f"{self.path}: database schema version {version}, "
                    f"expected {DB_SCHEMA_VERSION}"
                )

    def add(
        self,
        *,
        status: str,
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
        ("error") needs ``error`` and has no result.
        """
        if status not in STATUSES:
            raise StorageError(f"unknown status {status!r}; allowed: {', '.join(STATUSES)}")
        if status == "ok" and (summary is None or result is None or data_sha256 is None):
            raise StorageError("a successful run needs summary, result and data_sha256")
        if status == "error" and (not error or result is not None):
            raise StorageError("a failed run needs an error message and no result")
        created_at = now if now is not None else datetime.now(UTC)
        if created_at.tzinfo is None:
            raise StorageError("now must be timezone-aware")
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO runs (created_at, status, engine_version, input_text, "
                "strategy_json, summary_json, result_json, data_sha256, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    created_at.astimezone(UTC).isoformat(),
                    status,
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
        return Run(*_summary_fields(row[:8]), result=_loads(row[8]), data_sha256=row[9])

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
    run_id, created_at, status, engine_version, input_text, strategy, summary, error = row
    return (
        run_id,
        datetime.fromisoformat(created_at),
        status,
        engine_version,
        input_text,
        json.loads(strategy),
        _loads(summary),
        error,
    )


def _dumps(value: dict[str, Any] | None) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False, allow_nan=False)


def _loads(value: str | None) -> dict[str, Any] | None:
    return None if value is None else json.loads(value)
