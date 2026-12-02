import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.error import URLError
from unittest.mock import Mock

from src.ingestion import journal
from src.ingestion.synthetic_sales import load_week
from src.ingestion.weather import archive_sunday, load_weather, validate_response


class FakeResponse:
    def __init__(self, payload: dict):
        self.body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


def observations(day="2017-08-01", days=1):
    first = datetime.fromisoformat(day)
    hours = 24 * days
    return {"timezone": "America/Guayaquil", "hourly_units": {"temperature_2m": "°C", "precipitation": "mm"},
            "hourly": {"time": [(first + timedelta(hours=i)).isoformat(timespec="minutes") for i in range(hours)],
                       "temperature_2m": [12.0] * hours, "precipitation": [0.0] * hours}}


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
        payload = observations()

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

    def test_incomplete_response_is_retried_and_cached_file_is_revalidated(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            root = Path(temporary_dir)
            journal_path = root / "journal.sqlite3"
            incomplete = observations()
            incomplete["hourly"]["precipitation"][-1] = None
            opener = Mock(side_effect=[FakeResponse(incomplete), FakeResponse(observations()),
                                       FakeResponse(incomplete), FakeResponse(observations())])
            def load():
                return load_weather(root, journal_path, "quito", -0.1807, -78.4678,
                                    "2017-08-01", "2017-08-01", opener=opener)

            with self.assertRaisesRegex(ValueError, "precipitation"):
                load()
            self.assertFalse(list(root.glob("*.json")))
            path = load()["path"]
            self.assertEqual(load()["status"], "SKIPPED")
            # A success recorded by an older loader may point to an incomplete file.
            old = json.dumps(incomplete).encode()
            path.write_bytes(old)
            with self.assertRaises(ValueError):
                load()
            self.assertEqual(path.read_bytes(), old)
            self.assertEqual(load()["record_count"], 24)
            self.assertEqual(load()["status"], "SKIPPED")
            self.assertEqual(opener.call_count, 4)
            self.assertEqual([r["status"] for r in journal.recent_attempts(journal_path)],
                             ["SKIPPED", "SUCCESS", "FAILED", "SKIPPED", "SUCCESS", "FAILED"])

    def test_response_requires_exact_hours_units_and_valid_values(self):
        for field, value in [("time", ["2017-08-01T00:00"] * 24), ("time", []),
                             ("temperature_2m", [12] * 23), ("temperature_2m", [True] * 24),
                             ("precipitation", [-1] * 24), ("temperature_2m", [float("nan")] * 24)]:
            with self.subTest(field=field, value=value[0] if value else None):
                payload = observations()
                payload["hourly"][field] = value
                with self.assertRaises(ValueError):
                    validate_response(payload, date(2017, 8, 1), date(2017, 8, 1), ("temperature_2m", "precipitation"))
        for field, value in [("timezone", "GMT"), ("hourly", None), ("hourly_units", {"precipitation": "inch"})]:
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    validate_response({**observations(), field: value}, date(2017, 8, 1),
                                      date(2017, 8, 1), ("precipitation",))

    def test_request_profiles_and_periods_have_independent_files(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            root = Path(temporary_dir)
            opener = Mock(return_value=FakeResponse(observations()))
            args = dict(output_dir=root, journal_path=root / "journal.db", location="quito",
                        start_date="2017-08-01", end_date="2017-08-01",
                        latitude=-0.1807, longitude=-78.4678, opener=opener)
            profiles = [{}, {"latitude": -0.18071}, {"api_url": "https://example.test/archive"},
                        {"variables": ("precipitation",)}]
            results = [load_weather(**(args | changes)) for changes in profiles]
            opener.return_value = FakeResponse(observations(days=2))
            results.append(load_weather(**(args | {"end_date": "2017-08-02"})))
            self.assertEqual(len({r["path"] for r in results}), 5)
            self.assertEqual(len({r["batch_id"] for r in results}), 5)
            self.assertEqual(load_weather(**args)["status"], "SKIPPED")
            self.assertEqual(opener.call_count, 5)

    def test_archive_delay_only_selects_available_full_weeks(self):
        self.assertEqual(archive_sunday(date(2026, 12, 2)), date(2026, 11, 22))
        self.assertEqual(archive_sunday(date(2026, 12, 4)), date(2026, 11, 29))

    def test_transient_network_failure_and_success_are_both_logged(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            root = Path(temporary_dir)
            journal_path = root / "journal.db"
            opener = Mock(side_effect=[URLError("temporary outage"), FakeResponse(observations())])
            args = dict(output_dir=root, journal_path=journal_path, location="quito",
                        latitude=-0.1807, longitude=-78.4678, start_date="2017-08-01",
                        end_date="2017-08-01", opener=opener, sleeper=lambda _: None)
            self.assertEqual(load_weather(**args)["status"], "SUCCESS")
            self.assertEqual(load_weather(**args)["status"], "SKIPPED")
            self.assertEqual(opener.call_count, 2)
            rows = journal.recent_attempts(journal_path)
            self.assertEqual([r["status"] for r in rows], ["SKIPPED", "SUCCESS", "FAILED"])
            self.assertIn("temporary outage", rows[-1]["error_text"])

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
