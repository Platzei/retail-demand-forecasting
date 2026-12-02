"""Evaluate the fixed forecasting procedure on non-overlapping past test periods."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.forecasting.models import metrics
from src.forecasting.pipeline import ForecastConfig, evaluate_sales, read_sales, sales_signature, write_result
from src.settings import data_directory


def evaluate_periods(rows: list[dict], config: ForecastConfig, periods: int = 4) -> dict:
    if periods < 1 or not rows:
        raise ValueError("Sales and a positive number of periods are required")
    latest = max(date.fromisoformat(row["week_start"]) for row in rows)
    evaluations, points = [], []
    for offset in reversed(range(periods)):
        cutoff = latest - timedelta(weeks=offset * config.test_weeks)
        history = [row for row in rows if date.fromisoformat(row["week_start"]) <= cutoff]
        result = evaluate_sales(history, config, today=cutoff + timedelta(days=7))
        if len(result["forecasts"]) != len({row["category_id"] for row in rows}):
            raise ValueError(f"Insufficient complete history at {cutoff}")
        chosen = {row["category_id"]: row["model"] for row in result["forecasts"]}
        selected_points = [row for row in result["backtest"] if row["split"] == "test" and row["model"] == chosen[row["category_id"]]]
        assert all(row["train_through"] < row["week_start"] <= cutoff.isoformat() for row in selected_points)
        points.extend(selected_points)
        evaluations.append({"data_through": cutoff.isoformat(), "series": result["series"],
                            "selected_test_metrics": [row for row in result["metrics"] if row["split"] == "test" and row["selected"]],
                            "backtest": selected_points})
    keys = [(p["category_id"], p["week_start"]) for p in points]
    assert len(keys) == len(set(keys)), "Test periods must not overlap"
    aggregate = []
    for category in sorted({p["category_id"] for p in points}):
        sample = [p for p in points if p["category_id"] == category]
        aggregate.append({"category_id": category, "category_name": sample[0]["category_name"],
                          "weeks": len(sample), "test_start": min(p["week_start"] for p in sample),
                          "test_end": max(p["week_start"] for p in sample),
                          **metrics([p["actual"] for p in sample], [p["predicted"] for p in sample])})
    return {"format_version": 1, "config": asdict(config), "sales_signature": sales_signature(rows),
            "periods": evaluations, "aggregate": aggregate}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=data_directory() / "processed" / "retail.sqlite3")
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "forecasting.json")
    parser.add_argument("--through", type=date.fromisoformat, default=date(2026, 11, 8),
                        help="Include complete sales weeks ending by this date (fixed experiment: 2026-11-08)")
    parser.add_argument("--periods", type=int, default=4)
    parser.add_argument("--output", type=Path, default=ROOT / "deliverables" / "historical-validation.json")
    args = parser.parse_args()
    config = ForecastConfig(**json.loads(args.config.read_text(encoding="utf-8")))
    rows = [row for row in read_sales(args.database)
            if date.fromisoformat(row["week_start"]) + timedelta(days=6) <= args.through]
    result = evaluate_periods(rows, config, args.periods)
    write_result(args.output, result)
    for score in result["aggregate"]:
        print(score)


if __name__ == "__main__":
    main()
