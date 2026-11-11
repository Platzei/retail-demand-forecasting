from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .models import MODEL_NAMES, metrics, predict


@dataclass(frozen=True)
class ForecastConfig:
    moving_average_window: int = 4
    min_train_weeks: int = 12
    validation_weeks: int = 8
    test_weeks: int = 8

    def __post_init__(self):
        if any(type(value) is not int or value < 1 for value in asdict(self).values()):
            raise ValueError("Forecast settings must be positive integers")
        if self.min_train_weeks < self.moving_average_window:
            raise ValueError("min_train_weeks must cover the moving average window")


def sales_signature(rows: list[dict]) -> str:
    # Only model inputs matter: a new journal attempt or weather update keeps this forecast valid.
    values = sorted((str(row["week_start"])[:10], str(row["category_id"]),
                     str(row["category_name"]), float(row["unit_sales"]), int(row["sales_complete"]))
                    for row in rows)
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode("utf-8")).hexdigest()


def read_sales(database: Path) -> list[dict]:
    if not database.exists():
        raise ValueError("Prepared database not found; run processing build first")
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(
            """SELECT m.week_start, m.category_id, c.name AS category_name,
                      m.unit_sales, m.sales_complete
               FROM mart_weekly_sales m JOIN dim_category c USING (category_id)
               ORDER BY category_id, week_start""")]


def _complete_tail(rows: list[dict], latest: date) -> list[dict]:
    tail = []
    expected = latest
    for row in reversed(rows):
        week = date.fromisoformat(row["week_start"])
        if week != expected or not row["sales_complete"]:
            break
        tail.append(row)
        expected -= timedelta(weeks=1)
    return list(reversed(tail))


def evaluate_sales(rows: list[dict], config: ForecastConfig, today: date | None = None) -> dict:
    if not rows:
        raise ValueError("Weekly sales mart is empty")
    today = today or date.today()
    groups = {}
    keys = set()
    for row in sorted(rows, key=lambda r: (r["category_id"], r["week_start"])):
        week = date.fromisoformat(row["week_start"])
        if week.weekday() != 0 or week + timedelta(days=6) >= today:
            raise ValueError("Only completed Monday-to-Sunday weeks may be used")
        units = row["unit_sales"]
        if not isinstance(units, (int, float)) or not math.isfinite(units) or units < 0:
            raise ValueError("Sales must be finite nonnegative numbers")
        if row["sales_complete"] not in (0, 1):
            raise ValueError("Invalid sales_complete flag")
        key = (row["category_id"], week)
        if key in keys:
            raise ValueError(f"Duplicate sales week: {key}")
        keys.add(key)
        groups.setdefault(row["category_id"], []).append(row)
    latest = max(date.fromisoformat(row["week_start"]) for row in rows)
    required = config.min_train_weeks + config.validation_weeks + config.test_weeks
    scores, backtest, forecasts, series = [], [], [], []
    for category, category_rows in groups.items():
        tail = _complete_tail(category_rows, latest)
        common = {"category_id": category, "category_name": category_rows[0]["category_name"]}
        info = {**common, "available_weeks": len(tail), "excluded_weeks": len(category_rows) - len(tail),
                "series_start": tail[0]["week_start"] if tail else None,
                "series_end": tail[-1]["week_start"] if tail else None}
        if len(tail) < required:
            info["reason"] = f"Нужно {required} полных недель подряд, доступно {len(tail)}."
            series.append(info)
            continue
        values = [row["unit_sales"] for row in tail]
        validation_start = len(tail) - config.validation_weeks - config.test_weeks
        test_start = len(tail) - config.test_weeks
        info.update(validation_start=tail[validation_start]["week_start"],
                    validation_end=tail[test_start - 1]["week_start"],
                    test_start=tail[test_start]["week_start"], test_end=tail[-1]["week_start"])
        category_scores = []
        for model in MODEL_NAMES:
            for split, start, end in (("validation", validation_start, test_start),
                                      ("test", test_start, len(tail))):
                predictions = []
                for index in range(start, end):
                    # The actual value of this week is unavailable at the forecast origin.
                    value = predict(model, values[:index], config.moving_average_window)
                    predictions.append(value)
                    backtest.append({**common, "model": model, "split": split,
                                     "week_start": tail[index]["week_start"],
                                     "train_through": tail[index - 1]["week_start"],
                                     "actual": values[index], "predicted": value})
                score = {**common, "model": model, "split": split, "weeks": end - start,
                         **metrics(values[start:end], predictions)}
                category_scores.append(score)
        # Model selection uses validation only; ties favor the baseline.
        chosen = min((s for s in category_scores if s["split"] == "validation"),
                     key=lambda s: s["mae"])["model"]
        for score in category_scores:
            score["selected"] = score["model"] == chosen
        scores.extend(category_scores)
        forecasts.append({**common, "model": chosen,
                          "week_start": (latest + timedelta(weeks=1)).isoformat(),
                          "train_through": latest.isoformat(),
                          "predicted": predict(chosen, values, config.moving_average_window)})
        series.append(info)
    return {"format_version": 1, "config": asdict(config), "sales_signature": sales_signature(rows),
            "data_through": latest.isoformat(), "series": series,
            "metrics": scores, "backtest": backtest, "forecasts": forecasts}


def write_result(output: Path, result: dict) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent,
                                         suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        os.replace(temporary, output)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def read_result(output: Path, rows: list[dict]) -> dict:
    if not output.exists():
        raise ValueError("Прогноз ещё не рассчитан.")
    result = json.loads(output.read_text(encoding="utf-8"))
    if result.get("format_version") != 1:
        raise ValueError("Формат прогноза изменился. Повторите расчёт.")
    if result.get("sales_signature") != sales_signature(rows):
        raise ValueError("Продажи изменились. Пересчитайте прогноз по обновлённой витрине.")
    return result


def build_forecast(database: Path, output: Path, config: ForecastConfig,
                   today: date | None = None) -> dict:
    if database.resolve() == output.resolve():
        raise ValueError("Forecast output must not overwrite the database")
    result = evaluate_sales(read_sales(database), config, today)
    result["created_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    write_result(output, result)
    return result
