CREATE TABLE processing_runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    error_text TEXT
);
CREATE TABLE quality_results (
    run_id TEXT NOT NULL REFERENCES processing_runs(run_id),
    check_name TEXT NOT NULL,
    check_type TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PASS', 'WARN', 'FAIL')),
    issue_count INTEGER NOT NULL,
    details TEXT NOT NULL,
    PRIMARY KEY (run_id, check_name)
);
CREATE TABLE source_files (
    run_id TEXT NOT NULL REFERENCES processing_runs(run_id),
    source_path TEXT NOT NULL,
    source TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    byte_count INTEGER NOT NULL,
    PRIMARY KEY (run_id, source_path)
);
CREATE TABLE lineage_weekly_sales (
    run_id TEXT NOT NULL,
    week_start TEXT NOT NULL,
    category_id TEXT NOT NULL,
    source_path TEXT NOT NULL,
    sales_records INTEGER NOT NULL,
    unit_sales INTEGER NOT NULL,
    PRIMARY KEY (run_id, week_start, category_id, source_path),
    FOREIGN KEY (run_id, source_path) REFERENCES source_files(run_id, source_path)
);
CREATE TABLE category_history (
    version_id INTEGER PRIMARY KEY,
    category_id TEXT NOT NULL,
    name TEXT NOT NULL,
    aliases_json TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    run_id TEXT NOT NULL REFERENCES processing_runs(run_id)
);
CREATE UNIQUE INDEX idx_current_category ON category_history(category_id) WHERE valid_to IS NULL;
ALTER TABLE mart_refresh ADD COLUMN run_id TEXT REFERENCES processing_runs(run_id);
