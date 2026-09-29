import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from urllib.error import URLError

from src.ingestion import journal
from src.ingestion.synthetic_sales import load_week
from src.ingestion.weather import load_weather


class FakeResponse:
    def __init__(self, payload: dict):
        self.body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


class IngestionTest(unittest.TestCase):
    def test_synthetic_sales_success_then_skip(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            root = Path(temporary_dir)
            output_dir = root / "sales"
            journal_path = root / "journal.sqlite3"
            first = load_week(output_dir, journal_path, date(2026, 9, 14), date(2026, 9, 29))
            original = first["path"].read_bytes()
            second = load_week(output_dir, journal_path, date(2026, 9, 14), date(2026, 9, 29))
            self.assertEqual(first["record_count"], 84)
            self.assertEqual(second["status"], "SKIPPED")
            self.assertEqual(first["path"].read_bytes(), original)
            self.assertEqual(
                [row["status"] for row in journal.recent_attempts(journal_path)],
                ["SKIPPED", "SUCCESS"],
            )

    def test_synthetic_sales_rejects_unfinished_week(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            root = Path(temporary_dir)
            with self.assertRaises(ValueError):
                load_week(root / "sales", root / "journal.sqlite3", date(2026, 9, 28), date(2026, 9, 29))

    def test_weather_success_then_skip(self):
        payload = {
            "hourly": {
                "time": ["2017-08-01T00:00", "2017-08-01T01:00"],
                "temperature_2m": [12.0, 13.0],
                "precipitation": [0.0, 0.1],
            }
        }

        with tempfile.TemporaryDirectory() as temporary_dir:
            root = Path(temporary_dir)
            calls = 0

            def opener(request, timeout):
                nonlocal calls
                calls += 1
                return FakeResponse(payload)

            arguments = {
                "output_dir": root / "raw" / "weather",
                "journal_path": root / "journal.sqlite3",
                "location": "quito",
                "latitude": -0.1807,
                "longitude": -78.4678,
                "start_date": "2017-08-01",
                "end_date": "2017-08-01",
                "opener": opener,
                "sleeper": lambda _: None,
            }
            first = load_weather(**arguments)
            second = load_weather(**arguments)

            self.assertEqual(first["status"], "SUCCESS")
            self.assertEqual(second["status"], "SKIPPED")
            self.assertEqual(calls, 1)
            statuses = [row["status"] for row in journal.recent_attempts(arguments["journal_path"])]
            self.assertEqual(statuses, ["SKIPPED", "SUCCESS"])

    def test_weather_failure_is_logged_and_keeps_existing_file(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            root = Path(temporary_dir)
            output_dir = root / "raw" / "weather"
            output_dir.mkdir(parents=True)
            output_path = output_dir / "quito_2017-08-02_2017-08-02.json"
            output_path.write_text("previous data", encoding="utf-8")

            def failing_opener(request, timeout):
                raise URLError("test connection error")

            with self.assertRaises(RuntimeError):
                load_weather(
                    output_dir=output_dir,
                    journal_path=root / "journal.sqlite3",
                    location="quito",
                    latitude=-0.1807,
                    longitude=-78.4678,
                    start_date="2017-08-02",
                    end_date="2017-08-02",
                    retries=2,
                    opener=failing_opener,
                    sleeper=lambda _: None,
                )

            self.assertEqual(output_path.read_text(encoding="utf-8"), "previous data")
            row = journal.recent_attempts(root / "journal.sqlite3", 1)[0]
            self.assertEqual(row["status"], "FAILED")
            self.assertIn("test connection error", row["error_text"])


if __name__ == "__main__":
    unittest.main()
