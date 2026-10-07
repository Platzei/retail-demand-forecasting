CREATE TABLE mart_load_attempts (
    attempt_id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    period_from TEXT,
    period_to TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    record_count INTEGER,
    file_count INTEGER,
    error_text TEXT,
    duration_seconds REAL
);
CREATE TABLE mart_refresh (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    refreshed_at TEXT NOT NULL,
    journal_available INTEGER NOT NULL CHECK (journal_available IN (0, 1))
);
