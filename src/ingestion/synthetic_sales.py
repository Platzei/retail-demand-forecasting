from __future__ import annotations

import csv
import os
import random
from datetime import date, timedelta
from pathlib import Path

from . import journal


SOURCE = "synthetic_sales"
DEFAULT_START = date(2024, 1, 1)
STORES = (("quito-1", -0.1807, -78.4678), ("quito-2", -0.2100, -78.4900))
CATEGORIES = ("bakery", "beverages", "dairy", "fruit", "meat", "vegetables")


def last_complete_week(today: date | None = None) -> date:
    current = today or date.today()
    return current - timedelta(days=current.weekday() + 1)


def load_week(output_dir: Path, journal_path: Path, monday: date, today: date | None = None) -> dict:
    if monday.weekday() != 0:
        raise ValueError("week_start must be a Monday")
    sunday = monday + timedelta(days=6)
    if sunday > last_complete_week(today):
        raise ValueError("Only completed weeks may be generated")

    batch_id = monday.isoformat()
    output_path = output_dir / f"sales_{batch_id}.csv"
    if output_path.exists() and journal.was_successful(journal_path, SOURCE, batch_id):
        attempt_id = journal.start_attempt(journal_path, SOURCE, batch_id, batch_id, sunday.isoformat())
        journal.finish_attempt(journal_path, attempt_id, "SKIPPED", file_count=1)
        return {"status": "SKIPPED", "path": output_path, "batch_id": batch_id}

    attempt_id = journal.start_attempt(journal_path, SOURCE, batch_id, batch_id, sunday.isoformat())
    temporary_path = output_path.with_suffix(".csv.tmp")
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        count = 0
        with temporary_path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(("date", "store_id", "city", "latitude", "longitude", "category", "unit_sales"))
            for day_offset in range(7):
                day = monday + timedelta(days=day_offset)
                for store_id, latitude, longitude in STORES:
                    for category in CATEGORIES:
                        # Stable seed makes the same source period reproducible after a retry.
                        seed = f"{day.isoformat()}:{store_id}:{category}"
                        noise = random.Random(seed).randint(-8, 8)
                        category_base = 30 + 8 * CATEGORIES.index(category)
                        weekend = 12 if day.weekday() >= 5 else 0
                        season = (day.timetuple().tm_yday // 30) % 6
                        units = max(0, category_base + weekend + season + noise)
                        writer.writerow((day, store_id, "Quito", latitude, longitude, category, units))
                        count += 1
        os.replace(temporary_path, output_path)
        journal.finish_attempt(journal_path, attempt_id, "SUCCESS", record_count=count, file_count=1)
        return {"status": "SUCCESS", "path": output_path, "batch_id": batch_id, "record_count": count}
    except Exception as error:
        journal.finish_attempt(journal_path, attempt_id, "FAILED", error_text=str(error))
        raise


def load_through(
    output_dir: Path,
    journal_path: Path,
    start: date = DEFAULT_START,
    through: date | None = None,
    today: date | None = None,
) -> list[dict]:
    if start.weekday() != 0:
        raise ValueError("start must be a Monday")
    final_day = through or last_complete_week(today)
    if final_day > last_complete_week(today):
        raise ValueError("through must not include an incomplete week")
    results = []
    monday = start
    while monday + timedelta(days=6) <= final_day:
        results.append(load_week(output_dir, journal_path, monday, today))
        monday += timedelta(days=7)
    return results
