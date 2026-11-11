import copy
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from src.forecasting.models import metrics, predict
from src.forecasting.pipeline import (ForecastConfig, evaluate_sales, read_result,
                                      sales_signature, write_result)


def sales_rows(count=40):
    start = date(2024, 1, 1)
    return [{"week_start": (start + timedelta(weeks=i)).isoformat(), "category_id": "bakery",
             "category_name": "Выпечка", "unit_sales": 100 + i, "sales_complete": 1}
            for i in range(count)]


class ForecastingTest(unittest.TestCase):
    def test_model_values_and_zero_volume_metrics(self):
        self.assertEqual(predict("naive", [10, 20, 30, 40]), 40)
        self.assertEqual(predict("moving_average", [200, 10, 20, 30, 40]), 25)
        self.assertEqual(metrics([0, 10], [3, 7]), {"mae": 3, "rmse": 3, "wape_percent": 60})
        self.assertIsNone(metrics([0, 0], [0, 1])["wape_percent"])

    def test_rolling_origin_and_model_selection_ignore_future_values(self):
        rows = sales_rows()
        original = evaluate_sales(rows, ForecastConfig())
        self.assertEqual(len(original["backtest"]), 32)
        self.assertEqual(original["forecasts"][0]["model"], "naive")
        info = original["series"][0]
        self.assertLess(info["validation_end"], info["test_start"])
        for row in original["backtest"]:
            self.assertEqual(date.fromisoformat(row["week_start"]) - date.fromisoformat(row["train_through"]),
                             timedelta(weeks=1))
            index = next(i for i, sale in enumerate(rows) if sale["week_start"] == row["week_start"])
            expected = (rows[index - 1]["unit_sales"] if row["model"] == "naive"
                        else sum(r["unit_sales"] for r in rows[index - 4:index]) / 4)
            self.assertEqual(row["predicted"], expected)
        changed = copy.deepcopy(rows)
        for row in changed[-8:]:
            row["unit_sales"] = 10000
        updated = evaluate_sales(changed, ForecastConfig())
        self.assertEqual([r for r in original["metrics"] if r["split"] == "validation"],
                         [r for r in updated["metrics"] if r["split"] == "validation"])
        self.assertEqual(original["forecasts"][0]["model"], updated["forecasts"][0]["model"])
        first_test = info["test_start"]
        self.assertEqual([r["predicted"] for r in original["backtest"] if r["week_start"] == first_test],
                         [r["predicted"] for r in updated["backtest"] if r["week_start"] == first_test])

    def test_gap_and_partial_week_start_a_new_contiguous_series(self):
        for incomplete in (True, False):
            with self.subTest(incomplete=incomplete):
                rows = sales_rows()
                if incomplete:
                    rows[5]["sales_complete"] = 0
                else:
                    rows.pop(5)
                result = evaluate_sales(rows, ForecastConfig())
                self.assertEqual(result["series"][0]["available_weeks"], 34)
                self.assertEqual(result["series"][0]["series_start"], sales_rows()[6]["week_start"])
                self.assertEqual(len(result["forecasts"]), 1)

    def test_short_and_stale_categories_do_not_get_a_forecast(self):
        rows = sales_rows()
        stale = [{**row, "category_id": "dairy", "category_name": "Молоко"} for row in rows[:-1]]
        result = evaluate_sales(rows + stale, ForecastConfig())
        self.assertEqual([r["category_id"] for r in result["forecasts"]], ["bakery"])
        self.assertIn("reason", result["series"][1])
        short = evaluate_sales(sales_rows(27), ForecastConfig())
        self.assertEqual(short["forecasts"], [])
        self.assertIn("28", short["series"][0]["reason"])
        rows[-1]["sales_complete"] = 0
        self.assertEqual(evaluate_sales(rows, ForecastConfig())["forecasts"], [])

    def test_invalid_config_and_unfinished_weeks_are_rejected(self):
        for settings in ({"test_weeks": 0}, {"validation_weeks": True}, {"moving_average_window": 13}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                ForecastConfig(**settings)
        rows = sales_rows()
        with self.assertRaisesRegex(ValueError, "completed"):
            evaluate_sales(rows, ForecastConfig(), today=date.fromisoformat(rows[-1]["week_start"]))
        for bad_value in (-1, float("nan"), float("inf")):
            changed = copy.deepcopy(rows)
            changed[0]["unit_sales"] = bad_value
            with self.subTest(bad_value=bad_value), self.assertRaisesRegex(ValueError, "nonnegative"):
                evaluate_sales(changed, ForecastConfig())
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            evaluate_sales(rows + [rows[0]], ForecastConfig())

    def test_result_is_repeatable_and_snapshot_changes_invalidate_it(self):
        rows = sales_rows()
        first = evaluate_sales(rows, ForecastConfig())
        self.assertEqual(first, evaluate_sales(list(reversed(rows)), ForecastConfig()))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "forecast.json"
            write_result(output, first)
            self.assertEqual(read_result(output, rows), first)
            # A failed replacement preserves the previous complete result and removes its temp file.
            with patch("src.forecasting.pipeline.os.replace", side_effect=OSError("file busy")):
                with self.assertRaises(OSError):
                    write_result(output, {**first, "created_at": "changed"})
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), first)
            self.assertEqual(list(Path(directory).glob("*.tmp")), [])
            rows[0]["unit_sales"] += 1
            with self.assertRaisesRegex(ValueError, "Продажи изменились"):
                read_result(output, rows)
        self.assertNotEqual(first["sales_signature"], sales_signature(rows))


if __name__ == "__main__":
    unittest.main()
