CREATE TABLE mart_pipeline_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    command TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    error_text TEXT,
    journal_available INTEGER NOT NULL CHECK (journal_available IN (0, 1))
);
