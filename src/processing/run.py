from __future__ import annotations

import argparse
import csv
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .pipeline import prepare_data
from src.ingestion.weather import configured_weather_directory
from src.settings import data_directory


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def show_summary(database: Path) -> None:
    if not database.exists():
        raise ValueError("Prepared database not found; run build first")
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        print(f"Schema version: {connection.execute('PRAGMA user_version').fetchone()[0]}")
        for table in ("dim_city", "dim_store", "dim_category", "staging_sales_daily",
                      "staging_weather_hourly", "mart_weekly_sales", "mart_load_attempts"):
            print(f"{table}: {connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]} rows")
        print("Latest week: category | units | sales_complete | weather_complete | weather_hours")
        for row in connection.execute(
            """SELECT week_start, category_id, unit_sales, sales_complete, weather_complete, weather_hours
               FROM mart_weekly_sales
               WHERE week_start = (SELECT MAX(week_start) FROM mart_weekly_sales) ORDER BY category_id"""
        ):
            print(" | ".join(str(value) for value in row))


def export_mart(database: Path, output: Path) -> None:
    with closing(sqlite3.connect(database)) as connection:
        cursor = connection.execute("SELECT * FROM mart_weekly_sales ORDER BY week_start, category_id")
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_suffix(".csv.tmp")
        with temporary.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow([column[0] for column in cursor.description])
            writer.writerows(cursor)
        os.replace(temporary, output)


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare daily data and the weekly sales mart")
    parser.add_argument("command", choices=("build", "summary"))
    parser.add_argument("--raw-dir", type=Path, default=data_directory() / "raw")
    parser.add_argument("--database", type=Path, default=data_directory() / "processed" / "retail.sqlite3")
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "config/project.json")
    parser.add_argument("--references", type=Path, default=PROJECT_ROOT / "config" / "references.json")
    parser.add_argument("--journal", type=Path, help="Defaults to ingestion_journal.sqlite3 beside raw-dir")
    args = parser.parse_args()
    try:
        if args.command == "build":
            config = json.loads(args.config.read_text(encoding="utf-8"))
            directory = configured_weather_directory(args.raw_dir, config)
            result = prepare_data(args.raw_dir, args.database, args.references, args.journal, weather_dir=directory)
            for key, value in result.items():
                print(f"{key}: {value}")
            output = args.database.parent / "weekly_sales.csv"
            export_mart(args.database, output)
            print(f"Weekly mart: {output}")
        else:
            show_summary(args.database.resolve())
        return 0
    except Exception as error:
        print(f"FAILED: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
