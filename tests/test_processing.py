import csv
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

from src.ingestion.synthetic_sales import load_week
from src.processing.pipeline import MIGRATIONS_DIR, migrate, prepare_data
from src.processing.run import export_mart


REFERENCES = Path(__file__).resolve().parents[1] / "config" / "references.json"


class ProcessingTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.raw = self.root / "raw"
        self.database = self.root / "retail.sqlite3"
        load_week(self.raw / "synthetic_sales", self.root / "journal.sqlite3",
                  date(2026, 9, 14), date(2026, 9, 29))
        weather_dir = self.raw / "weather"
        weather_dir.mkdir()
        self.weather_path = weather_dir / "quito_2026-09-14_2026-09-20.json"
        start = datetime(2026, 9, 14)
        self.payload = {
            "timezone": "America/Guayaquil",
            "hourly_units": {"temperature_2m": "°C", "precipitation": "mm"},
            "hourly": {
                "time": [(start + timedelta(hours=i)).isoformat(timespec="minutes") for i in range(168)],
                "temperature_2m": [10.0] * 168,
                "precipitation": [1.0] * 168,
            },
        }
        self.write_weather()

    def write_weather(self):
        self.weather_path.write_text(json.dumps(self.payload), encoding="utf-8")

    def build(self, references=REFERENCES):
        return prepare_data(self.raw, self.database, references)

    def query(self, sql):
        with closing(sqlite3.connect(self.database)) as connection:
            return connection.execute(sql).fetchall()

    def write_sales_copy(self, row):
        path = self.raw / "synthetic_sales" / "sales_copy.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(row))
            writer.writeheader()
            writer.writerow(row)

    def first_sale(self):
        path = self.raw / "synthetic_sales" / "sales_2026-09-14.csv"
        with path.open(encoding="utf-8", newline="") as stream:
            return next(csv.DictReader(stream))

    def test_weekly_totals_weather_and_repeat(self):
        result = self.build()
        self.assertEqual((result["sales_rows"], result["weather_rows"], result["mart_rows"]), (84, 168, 6))
        self.assertEqual(self.query("SELECT DISTINCT temperature_mean_c, precipitation_sum_mm, "
                                    "sales_complete, weather_complete FROM mart_weekly_sales"),
                         [(10.0, 168.0, 1, 1)])
        daily_total = self.query("SELECT SUM(unit_sales) FROM staging_sales_daily")[0][0]
        self.assertEqual(self.query("SELECT SUM(unit_sales) FROM mart_weekly_sales")[0][0], daily_total)
        before = self.query("SELECT * FROM mart_weekly_sales ORDER BY category_id")
        self.build()
        self.assertEqual(self.query("SELECT * FROM mart_weekly_sales ORDER BY category_id"), before)
        output = self.root / "weekly.csv"
        export_mart(self.database, output)
        with output.open(encoding="utf-8-sig", newline="") as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 6)

    def test_resolves_aliases_and_removes_overlapping_duplicates(self):
        row = self.first_sale()
        row.update(store_id=" QUITO_1 ", category=" Выпечка ", city=" quito ")
        self.write_sales_copy(row)
        shutil.copyfile(self.weather_path, self.weather_path.parent / "quito_copy.json")
        result = self.build()
        self.assertEqual(result["sales_duplicates"], 1)
        self.assertEqual(result["weather_duplicates"], 168)
        self.assertEqual(result["sales_rows"], 84)
        self.assertEqual(self.query("SELECT DISTINCT precipitation_sum_mm FROM mart_weekly_sales"), [(168.0,)])

    def test_conflicting_duplicate_keeps_previous_mart(self):
        self.build()
        before = self.query("SELECT * FROM mart_weekly_sales ORDER BY category_id")
        row = self.first_sale()
        row["unit_sales"] = str(int(row["unit_sales"]) + 1)
        self.write_sales_copy(row)
        with self.assertRaisesRegex(ValueError, "Conflicting duplicate"):
            self.build()
        self.assertEqual(self.query("SELECT * FROM mart_weekly_sales ORDER BY category_id"), before)

    def test_missing_and_partial_weather_are_visible(self):
        self.weather_path.unlink()
        self.build()
        self.assertEqual(self.query("SELECT DISTINCT temperature_mean_c, precipitation_sum_mm, "
                                    "weather_hours, weather_complete FROM mart_weekly_sales"),
                         [(None, None, 0, 0)])
        self.payload["hourly"]["precipitation"][0] = None
        self.write_weather()
        self.build()
        self.assertEqual(self.query("SELECT DISTINCT temperature_mean_c, precipitation_sum_mm, "
                                    "weather_hours, weather_complete FROM mart_weekly_sales"),
                         [(10.0, None, 168, 0)])

    def test_source_schema_optional_field_and_missing_required_field(self):
        row = self.first_sale()
        row["new_optional_field"] = "ignored"
        self.write_sales_copy(row)
        self.assertEqual(self.build()["sales_duplicates"], 1)
        del row["unit_sales"]
        self.write_sales_copy(row)
        with self.assertRaisesRegex(ValueError, "missing required columns"):
            self.build()
        self.assertEqual(self.query("SELECT COUNT(*) FROM mart_weekly_sales"), [(6,)])

    def test_database_error_rolls_back_rebuild(self):
        self.build()
        before = self.query("SELECT * FROM mart_weekly_sales ORDER BY category_id")
        references = json.loads(REFERENCES.read_text(encoding="utf-8"))
        references["categories"].append(references["categories"][0])
        path = self.root / "references.json"
        path.write_text(json.dumps(references), encoding="utf-8")
        with self.assertRaises(sqlite3.IntegrityError):
            self.build(path)
        self.assertEqual(self.query("SELECT * FROM mart_weekly_sales ORDER BY category_id"), before)

    def test_migration_preserves_existing_data_and_rejects_newer_schema(self):
        self.build()
        before = self.query("SELECT * FROM mart_weekly_sales ORDER BY category_id")
        migrations = self.root / "migrations"
        shutil.copytree(MIGRATIONS_DIR, migrations)
        next_version = len(list(MIGRATIONS_DIR.glob("*.sql"))) + 1
        (migrations / f"{next_version:03d}_add_note.sql").write_text(
            "ALTER TABLE mart_weekly_sales ADD COLUMN note TEXT;", encoding="utf-8")
        with closing(sqlite3.connect(self.database)) as connection:
            self.assertEqual(migrate(connection, migrations), next_version)
            self.assertEqual(migrate(connection, migrations), next_version)
            after = connection.execute("SELECT * FROM mart_weekly_sales ORDER BY category_id").fetchall()
            self.assertEqual([row[:-1] for row in after], before)
            with self.assertRaisesRegex(ValueError, "newer than this program"):
                migrate(connection)


if __name__ == "__main__":
    unittest.main()
