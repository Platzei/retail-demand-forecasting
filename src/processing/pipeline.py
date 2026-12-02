from __future__ import annotations

import csv
import hashlib
import json
import math
import sqlite3
import uuid
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import governance


MIGRATIONS_DIR = Path(__file__).parent / "migrations"
SALES_COLUMNS = {"date", "store_id", "city", "category", "unit_sales"}


def migrate(connection: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> int:
    migrations = sorted(directory.glob("[0-9][0-9][0-9]_*.sql"))
    versions = [int(path.name.split("_", 1)[0]) for path in migrations]
    if versions != list(range(1, len(migrations) + 1)):
        raise ValueError("Schema migrations must have consecutive numbers starting at 001")
    current = connection.execute("PRAGMA user_version").fetchone()[0]
    if current > len(migrations):
        raise ValueError("Database schema is newer than this program; update the code")
    for version, path in zip(versions, migrations):
        if version > current:
            try:
                connection.executescript(
                    "BEGIN;\n" + path.read_text(encoding="utf-8")
                    + f"\nPRAGMA user_version = {version};\nCOMMIT;"
                )
            except Exception:
                connection.rollback()
                raise
    return len(migrations)


def _normalized(value: str) -> str:
    return value.strip().casefold()


def _entity_map(rows: list[dict], key: str) -> dict[str, str]:
    result = {}
    for row in rows:
        for alias in [row[key], row.get("name", row[key]), *row.get("aliases", [])]:
            name = _normalized(alias)
            if name in result and result[name] != row[key]:
                raise ValueError(f"Ambiguous reference name: {alias}")
            result[name] = row[key]
    return result


def _resolve(value: str, mapping: dict[str, str], field: str) -> str:
    try:
        return mapping[_normalized(value)]
    except KeyError:
        raise ValueError(f"Unknown {field}: {value}") from None


def _deduplicate(rows: dict, key: tuple, value: tuple, source: Path) -> int:
    if key in rows:
        if rows[key] != value:
            raise ValueError(f"Conflicting duplicate in {source.name}: {key}")
        return 1
    rows[key] = value
    return 0


def _read_sales(paths: list[Path], references: dict, origins: dict | None = None) -> tuple[dict, int]:
    cities = _entity_map(references["cities"], "city_id")
    stores = _entity_map(references["stores"], "store_id")
    categories = _entity_map(references["categories"], "category_id")
    store_cities = {row["store_id"]: row["city_id"] for row in references["stores"]}
    rows = {}
    duplicates = 0
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            missing = SALES_COLUMNS - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"{path.name}: missing required columns {sorted(missing)}")
            for row in reader:
                day = date.fromisoformat(row["date"].strip()).isoformat()
                store = _resolve(row["store_id"], stores, "store")
                category = _resolve(row["category"], categories, "category")
                city = _resolve(row["city"], cities, "city")
                if city != store_cities[store]:
                    raise ValueError(f"{path.name}: city does not match store {store}")
                units = int(row["unit_sales"])
                if units < 0:
                    raise ValueError(f"{path.name}: negative unit_sales")
                key = (day, store, category)
                duplicate = _deduplicate(rows, key, (units,), path)
                duplicates += duplicate
                if origins is not None and not duplicate:
                    origins[key] = f"synthetic_sales/{path.name}"
    return rows, duplicates


def _number(value, field: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"Invalid numeric weather value: {field}")
    if field == "precipitation" and value < 0:
        raise ValueError("Negative precipitation")
    return float(value)


def _read_weather(paths: list[Path], references: dict) -> tuple[dict, int]:
    cities = _entity_map(references["cities"], "city_id")
    timezones = {row["city_id"]: row["timezone"] for row in references["cities"]}
    rows = {}
    duplicates = 0
    for path in paths:
        city = _resolve(path.name.split("_", 1)[0], cities, "weather location")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("timezone") != timezones[city]:
            raise ValueError(f"{path.name}: unexpected timezone")
        units = payload.get("hourly_units", {})
        if units.get("temperature_2m") != "°C" or units.get("precipitation") != "mm":
            raise ValueError(f"{path.name}: expected temperature in °C and precipitation in mm")
        hourly = payload.get("hourly", {})
        fields = ("time", "temperature_2m", "precipitation")
        if any(not isinstance(hourly.get(field), list) for field in fields):
            raise ValueError(f"{path.name}: missing required hourly arrays")
        if len({len(hourly[field]) for field in fields}) != 1:
            raise ValueError(f"{path.name}: hourly arrays have different lengths")
        for stamp, temperature, precipitation in zip(*(hourly[field] for field in fields)):
            observed = datetime.fromisoformat(stamp)
            if observed.tzinfo is not None or observed.minute or observed.second or observed.microsecond:
                raise ValueError(f"{path.name}: expected local whole-hour timestamps")
            key = (city, observed.isoformat(timespec="minutes"))
            value = (_number(temperature, "temperature"), _number(precipitation, "precipitation"))
            duplicates += _deduplicate(rows, key, value, path)
    return rows, duplicates


def _week_start(day: date) -> str:
    return (day - timedelta(days=day.weekday())).isoformat()


def _build_mart(connection: sqlite3.Connection, references: dict) -> None:
    # Quito weather is city-level: both stores use one series, without doubling rainfall.
    cities = {store["city_id"] for store in references["stores"]}
    if len(cities) != 1:
        raise ValueError("The network mart currently supports stores in one city")
    city = next(iter(cities))
    connection.create_function("week_start", 1, lambda value: _week_start(date.fromisoformat(value[:10])))
    connection.execute(
        """
        INSERT INTO mart_weekly_sales
        WITH sales AS (
            SELECT week_start(sale_date) AS week, category_id,
                   SUM(unit_sales) AS units, COUNT(DISTINCT store_id) AS stores,
                   COUNT(*) AS records
            FROM staging_sales_daily GROUP BY week, category_id
        ), weather AS (
            SELECT week_start(observed_at) AS week, COUNT(*) AS hours,
                   COUNT(temperature_c) AS temperature_hours,
                   COUNT(precipitation_mm) AS precipitation_hours,
                   AVG(temperature_c) AS temperature, SUM(precipitation_mm) AS precipitation
            FROM staging_weather_hourly WHERE city_id = ? GROUP BY week
        )
        SELECT s.week, s.category_id, s.units, s.stores, s.records, s.records = ?,
               CASE WHEN w.temperature_hours = 168 THEN w.temperature END,
               CASE WHEN w.precipitation_hours = 168 THEN w.precipitation END,
               COALESCE(w.hours, 0),
               COALESCE(w.temperature_hours = 168 AND w.precipitation_hours = 168, 0)
        FROM sales s LEFT JOIN weather w ON s.week = w.week
        """,
        (city, 7 * len(references["stores"])),
    )


def _read_attempts(journal_path: Path) -> list[tuple]:
    if not journal_path.exists():
        return []
    with closing(sqlite3.connect(f"{journal_path.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            """SELECT id, source, batch_id, period_from, period_to, started_at, finished_at,
                      status, record_count, file_count, error_text
               FROM ingestion_runs WHERE source IN ('synthetic_sales', 'open_meteo') ORDER BY id"""
        ).fetchall()
    result = []
    for row in rows:
        duration = None
        if row[6]:
            duration = (datetime.fromisoformat(row[6]) - datetime.fromisoformat(row[5])).total_seconds()
        result.append((*row, duration))
    return result


def _replace_attempts(connection: sqlite3.Connection, attempts: list[tuple]) -> None:
    connection.execute("DELETE FROM mart_load_attempts")
    connection.executemany("INSERT INTO mart_load_attempts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", attempts)


def publish_pipeline_state(database: Path, journal_path: Path, result: dict) -> None:
    database.parent.mkdir(parents=True, exist_ok=True)
    attempts = _read_attempts(journal_path)
    with closing(sqlite3.connect(database)) as connection:
        migrate(connection)
        with connection:
            _replace_attempts(connection, attempts)
            connection.execute("INSERT OR REPLACE INTO mart_pipeline_state VALUES (1, ?, ?, ?, ?, ?, ?)",
                               (result["command"], result["started_at"], result.get("finished_at"),
                                result["status"], result.get("error"), int(journal_path.exists())))


def _prepare_data(raw_dir: Path, database: Path, reference_path: Path,
                  journal_path: Path | None, run_id: str, weather_dir: Path | None) -> dict:
    reference_bytes = reference_path.read_bytes()
    references = json.loads(reference_bytes.decode("utf-8"))
    if references.get("version") != 1:
        raise ValueError("Unsupported reference file version")
    sales_paths = sorted((raw_dir / "synthetic_sales").glob("*.csv"))
    weather_paths = sorted((weather_dir or raw_dir / "weather").glob("*.json"))
    if not sales_paths:
        raise ValueError("No sales files found; run ingestion first")
    expected_hashes = {path: hashlib.sha256(path.read_bytes()).hexdigest()
                       for path in [*sales_paths, *weather_paths]}
    expected_hashes[reference_path] = hashlib.sha256(reference_bytes).hexdigest()
    origins = {}
    sales, sales_duplicates = _read_sales(sales_paths, references, origins)
    weather, weather_duplicates = _read_weather(weather_paths, references)
    if not sales:
        raise ValueError("Sales files contain no records")
    checks = governance.quality_checks(sales, weather, references, sales_duplicates, weather_duplicates)
    governance.save_checks(database, run_id, checks)
    if any(row[2] == "FAIL" for row in checks):
        raise ValueError("Data quality checks failed; see quality_results")
    journal_path = journal_path or raw_dir.parent / "ingestion_journal.sqlite3"
    attempts = _read_attempts(journal_path)
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        version = migrate(connection)
        # Rebuild this small dataset in one transaction; failure keeps the previous tables.
        with connection:
            for table in ("mart_weekly_sales", "mart_refresh",
                          "staging_sales_daily", "staging_weather_hourly",
                          "dim_store", "dim_category", "dim_city"):
                connection.execute(f"DELETE FROM {table}")
            connection.executemany("INSERT INTO dim_city VALUES (?, ?, ?)",
                                   [(r["city_id"], r["name"], r["timezone"]) for r in references["cities"]])
            connection.executemany("INSERT INTO dim_store VALUES (?, ?, ?, ?)",
                                   [(r["store_id"], r["city_id"], r["latitude"], r["longitude"])
                                    for r in references["stores"]])
            connection.executemany("INSERT INTO dim_category VALUES (?, ?)",
                                   [(r["category_id"], r["name"]) for r in references["categories"]])
            connection.executemany("INSERT INTO staging_sales_daily VALUES (?, ?, ?, ?)",
                                   [(*key, *value) for key, value in sorted(sales.items())])
            connection.executemany("INSERT INTO staging_weather_hourly VALUES (?, ?, ?, ?)",
                                   [(*key, *value) for key, value in sorted(weather.items())])
            _build_mart(connection, references)
            _replace_attempts(connection, attempts)
            governance.save_sources(connection, run_id, raw_dir, [*sales_paths, *weather_paths],
                                    reference_path, expected_hashes)
            governance.save_lineage(connection, run_id, sales, origins)
            governance.update_category_history(connection, run_id, references["categories"])
            connection.execute("INSERT INTO mart_refresh VALUES (1, ?, ?, ?)",
                               (datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                int(journal_path.exists()), run_id))
            connection.execute("UPDATE processing_runs SET status='SUCCESS', finished_at=? WHERE run_id=?",
                               (governance.now(), run_id))
        mart_rows = connection.execute("SELECT COUNT(*) FROM mart_weekly_sales").fetchone()[0]
    return {"schema_version": version, "run_id": run_id, "sales_rows": len(sales), "weather_rows": len(weather),
            "sales_duplicates": sales_duplicates, "weather_duplicates": weather_duplicates,
            "mart_rows": mart_rows, "load_attempts": len(attempts)}


def prepare_data(raw_dir: Path, database: Path, reference_path: Path,
                 journal_path: Path | None = None, *, weather_dir: Path | None = None) -> dict:
    database.parent.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex
    with closing(sqlite3.connect(database)) as connection:
        migrate(connection)
        with connection:
            connection.execute("INSERT INTO processing_runs VALUES (?, ?, NULL, 'RUNNING', NULL)",
                               (run_id, governance.now()))
    try:
        return _prepare_data(raw_dir, database, reference_path, journal_path, run_id, weather_dir)
    except Exception as error:
        governance.record_failure(database, run_id, error)
        raise
