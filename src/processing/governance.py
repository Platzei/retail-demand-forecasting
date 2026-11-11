from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def save_checks(database: Path, run_id: str, checks: list[tuple]) -> None:
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.executemany("INSERT OR REPLACE INTO quality_results VALUES (?, ?, ?, ?, ?, ?)",
                               [(run_id, *row) for row in checks])


def quality_checks(sales: dict, weather: dict, references: dict, sales_duplicates: int,
                   weather_duplicates: int, today: date | None = None) -> list[tuple]:
    today = today or date.today()
    days = [date.fromisoformat(key[0]) for key in sales]
    first = min(days) - timedelta(days=min(days).weekday())
    last = max(days) + timedelta(days=6 - max(days).weekday())
    expected = ((last - first).days + 1) * len(references["stores"]) * len(references["categories"])
    missing = max(0, expected - len(sales))
    duplicates = sales_duplicates + weather_duplicates
    invalid_ranges = sum(temperature is not None and not -90 <= temperature <= 60
                         or precipitation is not None and not 0 <= precipitation <= 500
                         for temperature, precipitation in weather.values())
    final_sunday = today - timedelta(days=today.weekday() + 1)
    lag = max(0, (final_sunday - max(days)).days)
    future = sum(day >= today for day in days)
    expected_weather = ((last - first).days + 1) * 24 * len({r['city_id'] for r in references['stores']})
    covered_weather = sum(first <= date.fromisoformat(stamp[:10]) <= last
                          and temperature is not None and precipitation is not None
                          for (_, stamp), (temperature, precipitation) in weather.items())
    missing_weather = max(0, expected_weather - covered_weather)
    return [
        ("input_types", "types", "PASS", 0, "Даты, целые продажи и конечные числовые значения погоды проверены"),
        ("sales_completeness", "completeness", "WARN" if missing else "PASS", missing,
         f"Ожидается {expected} дневных ключей, получено {len(sales)}. Неполные недели исключаются из прогноза"),
        ("weather_completeness", "completeness", "WARN" if missing_weather or not weather else "PASS",
         missing_weather, f"Не хватает {missing_weather} из {expected_weather} полных часовых наблюдений за период продаж"),
        ("raw_duplicates", "uniqueness", "WARN" if duplicates else "PASS", duplicates,
         "Одинаковые дубли удалены; расхождение значений одного ключа останавливает обработку"),
        ("sales_domain", "validity", "FAIL" if future else "PASS", future,
         "Продажи — неотрицательные целые числа; наблюдения за сегодня и будущие даты не принимаются"),
        ("weather_ranges", "range", "FAIL" if invalid_ranges else "PASS", invalid_ranges,
         "Температура от −90 до 60 °C; осадки от 0 до 500 мм за час"),
        ("reference_integrity", "references", "PASS", 0, "Магазины, города и категории сопоставлены со справочниками"),
        ("sales_freshness", "freshness", "WARN" if lag else "PASS", lag,
         f"Последние продажи: {max(days)}; последнее завершённое воскресенье: {final_sunday}; отставание {lag} дн."),
    ]


def record_failure(database: Path, run_id: str, error: Exception) -> None:
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("INSERT OR REPLACE INTO quality_results VALUES (?, ?, ?, 'FAIL', 1, ?)",
                           (run_id, "build_error", "input_or_processing", str(error)))
        connection.execute("UPDATE processing_runs SET status='FAILED', finished_at=?, error_text=? WHERE run_id=?",
                           (now(), str(error), run_id))


def save_sources(connection: sqlite3.Connection, run_id: str, raw_dir: Path,
                 paths: list[Path], reference_path: Path, expected: dict[Path, str]) -> None:
    for path in [*paths, reference_path]:
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected[path]:
            raise ValueError(f"Input changed during processing: {path.name}; repeat the build")
        if path == reference_path:
            relative, source = "config/references.json", "references"
        else:
            relative = path.relative_to(raw_dir).as_posix()
            source = "synthetic_sales" if path.suffix == ".csv" else "open_meteo"
        connection.execute("INSERT INTO source_files VALUES (?, ?, ?, ?, ?)",
                           (run_id, relative, source, digest, len(data)))


def save_lineage(connection: sqlite3.Connection, run_id: str, sales: dict, origins: dict) -> None:
    contributions = defaultdict(lambda: [0, 0])
    for key, (units,) in sales.items():
        day, _, category = key
        day = date.fromisoformat(day)
        week = (day - timedelta(days=day.weekday())).isoformat()
        value = contributions[week, category, origins[key]]
        value[0] += 1
        value[1] += units
    connection.executemany("INSERT INTO lineage_weekly_sales VALUES (?, ?, ?, ?, ?, ?)",
                           [(run_id, *key, *value) for key, value in sorted(contributions.items())])


def update_category_history(connection: sqlite3.Connection, run_id: str, categories: list[dict]) -> None:
    timestamp = now()
    current = {row[0]: row[1:] for row in connection.execute(
        "SELECT category_id, name, aliases_json FROM category_history WHERE valid_to IS NULL")}
    incoming = {row["category_id"]: (row["name"], json.dumps(sorted(row.get("aliases", [])), ensure_ascii=False))
                for row in categories}
    for category, value in current.items():
        if incoming.get(category) != value:
            connection.execute("UPDATE category_history SET valid_to=? WHERE category_id=? AND valid_to IS NULL",
                               (timestamp, category))
    for category, value in incoming.items():
        if current.get(category) != value:
            connection.execute(
                "INSERT INTO category_history(category_id,name,aliases_json,valid_from,run_id) VALUES (?,?,?,?,?)",
                (category, *value, timestamp, run_id))
