from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from src.forecasting.pipeline import ForecastConfig, build_forecast
from src.ingestion.synthetic_sales import load_through
from src.ingestion.weather import DEFAULT_API_URL, archive_sunday, configured_weather_directory, load_weather
from src.processing.pipeline import prepare_data, publish_pipeline_state
from src.processing.run import export_mart, show_summary
from src.settings import PROJECT_ROOT, data_directory


@contextmanager
def exclusive_run(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b", buffering=0) as lock:
        if path.stat().st_size == 0:
            lock.write(b"0")
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("Another pipeline run is active") from None
        try:
            yield
        finally:
            lock.seek(0)
            if os.name == "nt":
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def run_pipeline(data_dir: Path, config: dict, update: bool = True,
                 references: Path = PROJECT_ROOT / "config" / "references.json",
                 forecast_config: Path = PROJECT_ROOT / "config" / "forecasting.json") -> dict:
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    clock = time.monotonic()
    result = {"started_at": started, "command": "update" if update else "prepare", "stages": {}}
    with exclusive_run(data_dir / ".pipeline.lock"):
        database = data_dir / "processed" / "retail.sqlite3"
        journal_path = data_dir / "ingestion_journal.sqlite3"
        publish_pipeline_state(database, journal_path, {**result, "status": "RUNNING"})
        try:
            raw = data_dir / "raw"
            directory = configured_weather_directory(raw, config)
            if update:
                start = date.fromisoformat(config["sales_start"])
                weeks = config.get("weather_lookback_weeks")
                if weeks is not None and (type(weeks) is not int or not 1 <= weeks <= 260):
                    raise ValueError("weather_lookback_weeks must be an integer in 1..260")
                sales = load_through(raw / "synthetic_sales", journal_path, start=start)
                result["stages"]["sales"] = {status: sum(r["status"] == status for r in sales)
                                              for status in ("SUCCESS", "SKIPPED")}
                weather = []
                sunday = archive_sunday()
                begin = start if weeks is None else max(start, sunday - timedelta(weeks=weeks) + timedelta(days=1))
                while begin <= sunday:
                    end = begin + timedelta(days=6)
                    weather.append(load_weather(
                        raw / "weather", journal_path,
                        config["location"], config["latitude"], config["longitude"],
                        begin.isoformat(), end.isoformat(), timeout=config["weather_timeout"],
                        retries=config["weather_retries"], api_url=config.get("weather_api_url", DEFAULT_API_URL)))
                    begin += timedelta(weeks=1)
                result["stages"]["weather"] = {status: sum(r["status"] == status for r in weather)
                                                for status in ("SUCCESS", "SKIPPED")}
            result["stages"]["processing"] = prepare_data(raw, database, references, weather_dir=directory)
            export_mart(database, database.parent / "weekly_sales.csv")
            settings = ForecastConfig(**json.loads(forecast_config.read_text(encoding="utf-8")))
            forecast = build_forecast(database, database.parent / "forecast.json", settings)
            if not forecast["forecasts"]:
                raise ValueError("No category has enough complete weeks for forecasting")
            result["stages"]["forecast"] = {"categories": len(forecast["forecasts"]),
                                             "week_start": forecast["forecasts"][0]["week_start"]}
            result["status"] = "SUCCESS"
            return result
        except Exception as error:
            result.update(status="FAILED", error=str(error))
            raise
        finally:
            result["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            result["duration_seconds"] = round(time.monotonic() - clock, 3)
            publish_pipeline_state(database, journal_path, result)
            with (data_dir / "pipeline_runs.jsonl").open("a", encoding="utf-8") as log:
                log.write(json.dumps(result, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Retail sales pipeline")
    parser.add_argument("command", choices=("update", "prepare", "status", "serve"))
    parser.add_argument("--data-dir", type=Path, default=data_directory())
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "config" / "project.json")
    args = parser.parse_args()
    try:
        if args.command == "serve":
            environment = {**os.environ, "PAS_DATA_DIR": str(args.data_dir.resolve())}
            return subprocess.call([sys.executable, "-m", "streamlit", "run",
                                    str(PROJECT_ROOT / "src" / "dashboard" / "app.py"),
                                    "--server.address", "127.0.0.1", "--server.headless", "true",
                                    "--browser.gatherUsageStats", "false"],
                                   cwd=PROJECT_ROOT, env=environment)
        if args.command == "status":
            show_summary((args.data_dir / "processed" / "retail.sqlite3").resolve())
        else:
            config = json.loads(args.config.read_text(encoding="utf-8"))
            print(json.dumps(run_pipeline(args.data_dir.resolve(), config, args.command == "update"),
                             ensure_ascii=False, indent=2))
        return 0
    except Exception as error:
        print(f"FAILED: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
