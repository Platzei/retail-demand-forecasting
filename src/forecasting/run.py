from __future__ import annotations

import argparse
import json
from pathlib import Path

from .models import MODEL_NAMES
from .pipeline import ForecastConfig, build_forecast, read_result, read_sales
from src.settings import data_directory


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def show_summary(result: dict) -> None:
    print(f"Data through: {result['data_through']}")
    print("Test: category | model | MAE (units) | RMSE (units) | WAPE (%) | selected")
    for score in result["metrics"]:
        if score["split"] != "test":
            continue
        wape = f"{score['wape_percent']:.2f}" if score["wape_percent"] is not None else "undefined"
        print(f"{score['category_id']} | {score['model']} | {score['mae']:.2f} | "
              f"{score['rmse']:.2f} | {wape} | {score['selected']}")
    print("Next week: category | week | model | predicted units")
    for row in result["forecasts"]:
        print(f"{row['category_id']} | {row['week_start']} | {row['model']} | {row['predicted']:.2f}")
    for row in result["series"]:
        if "reason" in row:
            print(f"SKIPPED {row['category_id']}: {row['reason']}")
    print(f"Models: {', '.join(MODEL_NAMES)}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare weekly sales forecasts and predict the next week")
    parser.add_argument("command", choices=("build", "summary"))
    parser.add_argument("--database", type=Path, default=data_directory() / "processed" / "retail.sqlite3")
    parser.add_argument("--output", type=Path, default=data_directory() / "processed" / "forecast.json")
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "config" / "forecasting.json")
    args = parser.parse_args()
    try:
        if args.command == "build":
            config = ForecastConfig(**json.loads(args.config.read_text(encoding="utf-8")))
            result = build_forecast(args.database, args.output, config)
            show_summary(result)
            print(f"Saved: {args.output}")
        else:
            result = read_result(args.output, read_sales(args.database))
            show_summary(result)
        return 0
    except Exception as error:
        print(f"FAILED: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
