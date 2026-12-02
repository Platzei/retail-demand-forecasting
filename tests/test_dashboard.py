import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from src.dashboard.data import filter_attempts, filter_sales, read_forecast, read_marts, sales_metrics
from src.forecasting.pipeline import ForecastConfig, build_forecast
from src.ingestion import journal
from src.ingestion.synthetic_sales import load_week
from src.processing.pipeline import prepare_data
from src.run import run_pipeline
from tests.test_ingestion import observations


PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_PATH = PROJECT_ROOT / "src" / "dashboard" / "app.py"


class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.raw = self.root / "raw"
        self.database = self.root / "retail.sqlite3"
        self.journal = self.root / "ingestion_journal.sqlite3"
        for monday in (date(2026, 9, 14), date(2026, 9, 21)):
            load_week(self.raw / "synthetic_sales", self.journal, monday, date(2026, 9, 29))
        attempt = journal.start_attempt(self.journal, "open_meteo", "test-unavailable")
        journal.finish_attempt(self.journal, attempt, "FAILED", error_text="test source unavailable")
        self.build()

    def build(self):
        return prepare_data(self.raw, self.database, PROJECT_ROOT / "config" / "references.json")

    def test_mart_snapshot_and_filters(self):
        sales, attempts, metadata = read_marts(self.database)
        self.assertTrue(metadata["journal_available"])
        self.assertEqual(len(sales), 12)
        self.assertEqual(len(attempts), 3)
        selected = filter_sales(sales, date(2026, 9, 21), date(2026, 9, 21), ["Выпечка"])
        self.assertEqual(len(selected), 1)
        self.assertEqual(sales_metrics(selected)["total"], int(selected.iloc[0]["unit_sales"]))
        self.assertIsNone(sales_metrics(selected)["change_percent"])
        today = attempts["started_at"].max().date()
        failed = filter_attempts(attempts, today, today, ["open_meteo"], ["FAILED"])
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed.iloc[0]["error_text"], "test source unavailable")
        self.assertIsNotNone(failed.iloc[0]["duration_seconds"])

    def test_week_comparison_rejects_gaps_and_incomplete_coverage(self):
        sales, _, _ = read_marts(self.database)
        metrics = sales_metrics(sales)
        current = sales.loc[sales["week_start"] == pd.Timestamp("2026-09-21"), "unit_sales"].sum()
        previous = sales.loc[sales["week_start"] == pd.Timestamp("2026-09-14"), "unit_sales"].sum()
        self.assertAlmostEqual(metrics["change_percent"], 100 * (current - previous) / previous)
        sales.loc[sales["week_start"] == pd.Timestamp("2026-09-14"), "week_start"] -= pd.Timedelta(weeks=1)
        self.assertIsNone(sales_metrics(sales)["change_percent"])
        sales["week_start"] = sales["week_start"].replace(pd.Timestamp("2026-09-07"), pd.Timestamp("2026-09-14"))
        sales.loc[0, "sales_complete"] = 0
        self.assertIsNone(sales_metrics(sales)["change_percent"])

    def test_journal_snapshot_changes_only_after_build(self):
        original_sales, attempts, _ = read_marts(self.database)
        self.assertEqual(len(attempts), 3)
        attempt = journal.start_attempt(self.journal, "open_meteo", "new-attempt")
        journal.finish_attempt(self.journal, attempt, "SKIPPED", file_count=1)
        self.assertEqual(len(read_marts(self.database)[1]), 3)
        self.build()
        new_sales, new_attempts, _ = read_marts(self.database)
        self.assertEqual(len(new_attempts), 4)
        pd.testing.assert_frame_equal(original_sales, new_sales)

    def test_upgrade_from_week7_preserves_sales(self):
        with closing(sqlite3.connect(self.database)) as connection:
            before = connection.execute("SELECT * FROM mart_weekly_sales ORDER BY week_start, category_id").fetchall()
            connection.executescript("""DROP TABLE mart_load_attempts; DROP TABLE mart_refresh;
                DROP TABLE mart_pipeline_state; DROP TABLE lineage_weekly_sales; DROP TABLE source_files; DROP TABLE quality_results;
                DROP TABLE category_history; DROP TABLE processing_runs; PRAGMA user_version=1;""")
        self.assertEqual(self.build()["schema_version"], 4)
        with closing(sqlite3.connect(self.database)) as connection:
            after = connection.execute("SELECT * FROM mart_weekly_sales ORDER BY week_start, category_id").fetchall()
        self.assertEqual(before, after)

    def test_failed_source_updates_operations_without_republishing_sales(self):
        data = self.root / "pipeline"
        database = data / "processed/retail.sqlite3"
        output = data / "processed/forecast.json"
        latest = date.today() - timedelta(days=date.today().weekday() + 1)
        first = latest - timedelta(weeks=30, days=6)
        config = {"sales_start": first.isoformat(), "weather_lookback_weeks": 1,
                  "location": "quito", "latitude": -0.1807, "longitude": -78.4678,
                  "weather_retries": 1, "weather_timeout": 1}
        def update(sunday, response):
            with patch("src.run.archive_sunday", return_value=sunday), patch(
                    "src.ingestion.weather._request_json", side_effect=response):
                return run_pipeline(data, config)
        earlier = latest - timedelta(weeks=1)
        update(earlier, [observations((earlier - timedelta(days=6)).isoformat(), 7)])
        before, _, metadata = read_marts(database)
        forecast = output.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "source unavailable"):
            update(latest, RuntimeError("source unavailable"))
        sales, attempts, failed = read_marts(database)
        pd.testing.assert_frame_equal(before, sales)
        self.assertEqual(metadata["governance"]["active_run"], failed["governance"]["active_run"])
        self.assertEqual(forecast, output.read_bytes())
        self.assertEqual(failed["pipeline"]["status"], "FAILED")
        self.assertTrue(failed["pipeline"]["finished_at"])
        self.assertEqual(attempts.iloc[0]["status"], "FAILED")
        self.assertEqual(attempts.iloc[0]["error_text"], "source unavailable")
        with patch.dict("os.environ", {"PAS_DATA_DIR": str(data)}):
            app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
            self.assertFalse(app.exception)
            self.assertIn("source unavailable", [item.value for item in app.error])
        update(latest, [observations((latest - timedelta(days=6)).isoformat(), 7)])
        recovered, attempts, metadata = read_marts(database)
        self.assertEqual(metadata["pipeline"]["status"], "SUCCESS")
        self.assertEqual(attempts.iloc[0]["status"], "SUCCESS")
        self.assertGreater(recovered["weather_complete"].sum(), sales["weather_complete"].sum())
        current = json.loads(output.read_bytes())
        for field in ("metrics", "forecasts", "sales_signature"):
            self.assertEqual(current[field], json.loads(forecast)[field])

    def test_app_filters_empty_selection_and_updated_mart(self):
        with patch("src.dashboard.data.read_marts", side_effect=lambda _: read_marts(self.database)):
            app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
            self.assertEqual(len(app.exception), 0)
            self.assertEqual([tab.label for tab in app.tabs], ["Продажи", "Загрузки", "Прогноз", "Качество данных"])
            app.multiselect(key="categories").set_value(["Выпечка"]).run()
            self.assertEqual(len(app.exception), 0)
            selected, _, _ = read_marts(self.database)
            units = selected.loc[selected["category_name"] == "Выпечка", "unit_sales"].sum()
            self.assertEqual(app.metric[0].value, f"{units:,}".replace(",", " "))
            app.multiselect(key="categories").set_value([]).run()
            self.assertEqual(len(app.exception), 0)
            self.assertTrue(any("нет данных" in item.value for item in app.info))
            app.multiselect(key="categories").set_value(["Выпечка"]).run()
            app.multiselect(key="statuses").set_value(["FAILED"]).run()
            self.assertEqual(len(app.exception), 0)
            self.assertTrue(any("test source unavailable" in str(table.value) for table in app.dataframe))
            load_week(self.raw / "synthetic_sales", self.journal, date(2026, 9, 28), date(2026, 10, 7))
            self.build()
            app.button(key="refresh").click().run()
            self.assertEqual(len(app.exception), 0)
            latest = read_marts(self.database)[0]
            units = latest.loc[latest["category_name"] == "Выпечка", "unit_sales"].sum()
            self.assertEqual(app.metric[0].value, f"{units:,}".replace(",", " "))
            self.assertEqual(app.multiselect(key="categories").value, ["Выпечка"])

    def test_missing_database_shows_setup_instruction(self):
        with patch("src.dashboard.data.read_marts", side_effect=ValueError("No prepared mart")):
            app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
            self.assertEqual(len(app.exception), 0)
            self.assertIn("src.processing.run build", app.code[0].value)

    def test_forecasts_filters_and_stale_result(self):
        for i in range(2, 30):
            load_week(self.raw / "synthetic_sales", self.journal,
                      date(2026, 9, 14) - timedelta(weeks=i - 1), date(2026, 9, 29))
        self.build()
        output = self.root / "forecast.json"
        build_forecast(self.database, output, ForecastConfig())
        with patch("src.dashboard.data.read_marts", side_effect=lambda _: read_marts(self.database)), \
                patch("src.dashboard.data.read_forecast", side_effect=lambda _, sales: read_forecast(output, sales)):
            app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
            self.assertEqual(len(app.exception), 0)
            app.multiselect(key="forecast_categories").set_value(["Выпечка"]).run()
            app.radio(key="forecast_split").set_value("Валидация").run()
            self.assertEqual(len(app.exception), 0)
            tables = [table.value for table in app.dataframe if "Прогноз, шт." in table.value.columns]
            self.assertEqual(len(tables), 1)
            self.assertEqual(tables[0]["Категория"].tolist(), ["Выпечка"])
            app.multiselect(key="forecast_categories").set_value([]).run()
            self.assertEqual(len(app.exception), 0)
            self.assertTrue(any("хотя бы одну" in item.value for item in app.info))
            load_week(self.raw / "synthetic_sales", self.journal, date(2026, 9, 28), date(2026, 10, 7))
            self.build()
            app.button(key="refresh").click().run()
            self.assertEqual(len(app.exception), 0)
            self.assertTrue(any("Продажи изменились" in item.value for item in app.info))


if __name__ == "__main__":
    unittest.main()
