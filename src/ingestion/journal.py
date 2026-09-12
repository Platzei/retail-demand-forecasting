from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


SCHEMA = """
CREATE TABLE IF NOT EXISTS ingestion_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    period_from TEXT,
    period_to TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED', 'SKIPPED')),
    record_count INTEGER,
    file_count INTEGER,
    error_text TEXT
);
CREATE INDEX IF NOT EXISTS idx_ingestion_success
    ON ingestion_runs(source, batch_id, status);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(db_path)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with _connect(db_path) as connection:
        connection.executescript(SCHEMA)


def was_successful(db_path: Path, source: str, batch_id: str) -> bool:
    initialize(db_path)
    with _connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT 1 FROM ingestion_runs
            WHERE source = ? AND batch_id = ? AND status = 'SUCCESS'
            LIMIT 1
            """,
            (source, batch_id),
        ).fetchone()
    return row is not None


def start_attempt(
    db_path: Path,
    source: str,
    batch_id: str,
    period_from: str | None = None,
    period_to: str | None = None,
) -> int:
    initialize(db_path)
    with _connect(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO ingestion_runs (
                source, batch_id, period_from, period_to, started_at, status
            ) VALUES (?, ?, ?, ?, ?, 'RUNNING')
            """,
            (source, batch_id, period_from, period_to, _now()),
        )
        return int(cursor.lastrowid)


def finish_attempt(
    db_path: Path,
    attempt_id: int,
    status: str,
    record_count: int | None = None,
    file_count: int | None = None,
    error_text: str | None = None,
) -> None:
    if status not in {"SUCCESS", "FAILED", "SKIPPED"}:
        raise ValueError(f"Unsupported final status: {status}")
    with _connect(db_path) as connection:
        connection.execute(
            """
            UPDATE ingestion_runs
            SET finished_at = ?, status = ?, record_count = ?, file_count = ?, error_text = ?
            WHERE id = ?
            """,
            (_now(), status, record_count, file_count, error_text, attempt_id),
        )


def recent_attempts(db_path: Path, limit: int = 20) -> list[sqlite3.Row]:
    initialize(db_path)
    with _connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        return connection.execute(
            """
            SELECT source, batch_id, period_from, period_to, started_at, finished_at,
                   status, record_count, file_count, error_text
            FROM ingestion_runs
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
