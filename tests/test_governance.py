import csv
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from src.ingestion.synthetic_sales import load_week
from src.processing import governance
from src.processing.pipeline import prepare_data
from src.run import exclusive_run, run_pipeline


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class GovernanceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.raw = self.root / "raw"
        self.database = self.root / "processed" / "retail.sqlite3"
        self.references = self.root / "references.json"
        self.references.write_bytes((PROJECT_ROOT / "config/references.json").read_bytes())
        for i in range(4):
            load_week(self.raw / "synthetic_sales", self.root / "ingestion_journal.sqlite3",
                      date(2026, 9, 7) + timedelta(weeks=i), date(2026, 10, 7))

    def build(self):
        return prepare_data(self.raw, self.database, self.references)

    def query(self, sql, parameters=()):
        with closing(sqlite3.connect(self.database)) as connection:
            return connection.execute(sql, parameters).fetchall()

    def test_quality_types_and_lineage_reconcile_with_the_mart(self):
        run = self.build()["run_id"]
        types = self.query("SELECT DISTINCT check_type FROM quality_results WHERE run_id=?", (run,))
        self.assertEqual({r[0] for r in types},
                         {"types", "completeness", "uniqueness", "validity", "range", "references", "freshness"})
        expected = self.query("SELECT week_start,category_id,unit_sales,sales_records FROM mart_weekly_sales ORDER BY 1,2")
        actual = self.query("""SELECT week_start,category_id,SUM(unit_sales),SUM(sales_records)
            FROM lineage_weekly_sales WHERE run_id=? GROUP BY 1,2 ORDER BY 1,2""", (run,))
        self.assertEqual(actual, expected)
        for path, digest in self.query("SELECT source_path,sha256 FROM source_files WHERE run_id=? AND source='synthetic_sales'", (run,)):
            self.assertEqual(hashlib.sha256((self.raw / path).read_bytes()).hexdigest(), digest)

    def test_invalid_input_is_audited_without_replacing_the_mart(self):
        self.build()
        before = self.query("SELECT * FROM mart_weekly_sales ORDER BY 1,2")
        path = next((self.raw / "synthetic_sales").glob("*.csv"))
        with path.open(encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        rows[0]["unit_sales"] = "not-a-number"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(before, self.query("SELECT * FROM mart_weekly_sales ORDER BY 1,2"))
        self.assertEqual(self.query("SELECT status FROM processing_runs ORDER BY started_at DESC LIMIT 1"), [("FAILED",)])
        self.assertTrue(self.query("SELECT details FROM quality_results WHERE status='FAIL'"))

    def test_weather_out_of_range_blocks_publication(self):
        self.build()
        before = self.query("SELECT * FROM mart_refresh")
        weather = self.raw / "weather"
        weather.mkdir()
        (weather / "quito_bad.json").write_text(json.dumps({
            "timezone": "America/Guayaquil", "hourly_units": {"temperature_2m": "°C", "precipitation": "mm"},
            "hourly": {"time": ["2026-09-07T00:00"], "temperature_2m": [80], "precipitation": [0]}}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "quality checks failed"):
            self.build()
        self.assertEqual(before, self.query("SELECT * FROM mart_refresh"))
        self.assertEqual(self.query("SELECT status,issue_count FROM quality_results WHERE check_name='weather_ranges' ORDER BY rowid DESC LIMIT 1"), [("FAIL", 1)])

    def test_history_only_changes_when_the_reference_changes(self):
        self.build()
        self.build()
        self.assertEqual(self.query("SELECT COUNT(*) FROM category_history"), [(6,)])
        references = json.loads(self.references.read_text(encoding="utf-8"))
        original = references["categories"][0]["name"]
        references["categories"][0]["name"] = "Хлеб и выпечка"
        self.references.write_text(json.dumps(references), encoding="utf-8")
        self.build()
        versions = self.query("SELECT name,valid_from,valid_to FROM category_history WHERE category_id='bakery' ORDER BY version_id")
        self.assertEqual([r[0] for r in versions], [original, "Хлеб и выпечка"])
        self.assertEqual(versions[0][2], versions[1][1])
        self.assertIsNone(versions[1][2])
        self.build()
        self.assertEqual(self.query("SELECT COUNT(*) FROM category_history"), [(7,)])

    def test_failed_transaction_does_not_publish_history_or_lineage(self):
        self.build()
        before = self.query("SELECT * FROM mart_refresh")
        with patch("src.processing.governance.update_category_history", side_effect=RuntimeError("test failure")):
            with self.assertRaisesRegex(RuntimeError, "test failure"):
                self.build()
        self.assertEqual(before, self.query("SELECT * FROM mart_refresh"))
        self.assertEqual(self.query("SELECT COUNT(DISTINCT run_id) FROM lineage_weekly_sales"), [(1,)])
        self.assertEqual(self.query("SELECT COUNT(*) FROM category_history"), [(6,)])

    def test_input_change_during_build_does_not_publish_a_false_hash(self):
        self.build()
        before = self.query("SELECT * FROM mart_refresh")
        original = governance.save_sources
        def change_input(*args):
            path = next((self.raw / "synthetic_sales").glob("*.csv"))
            path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            return original(*args)
        with patch("src.processing.governance.save_sources", side_effect=change_input):
            with self.assertRaisesRegex(ValueError, "Input changed"):
                self.build()
        self.assertEqual(before, self.query("SELECT * FROM mart_refresh"))

    def test_pipeline_lock_rejects_overlap_and_releases_after_error(self):
        lock = self.root / ".pipeline.lock"
        with exclusive_run(lock):
            with self.assertRaisesRegex(RuntimeError, "active"):
                with exclusive_run(lock):
                    self.fail("Concurrent run acquired the lock")
        with self.assertRaises(ValueError):
            with exclusive_run(lock):
                raise ValueError("simulated crash")
        with exclusive_run(lock):
            pass

    def test_offline_pipeline_runs_end_to_end_and_is_repeatable(self):
        for i in range(4, 30):
            load_week(self.raw / "synthetic_sales", self.root / "ingestion_journal.sqlite3",
                      date(2026, 9, 7) - timedelta(weeks=i - 3), date(2026, 10, 7))
        first = run_pipeline(self.root, {}, update=False, references=self.references)
        before = json.loads((self.root / "processed/forecast.json").read_text(encoding="utf-8"))
        second = run_pipeline(self.root, {}, update=False, references=self.references)
        after = json.loads((self.root / "processed/forecast.json").read_text(encoding="utf-8"))
        self.assertEqual(first["status"], "SUCCESS")
        self.assertEqual(second["stages"]["forecast"]["categories"], 6)
        self.assertEqual(before["forecasts"], after["forecasts"])
        self.assertEqual(self.query("SELECT COUNT(*) FROM category_history"), [(6,)])
        self.assertEqual(len((self.root / "pipeline_runs.jsonl").read_text(encoding="utf-8").splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
