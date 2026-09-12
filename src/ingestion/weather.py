from __future__ import annotations

import json
import os
import re
import time
from datetime import date
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import journal


SOURCE = "open_meteo"
DEFAULT_API_URL = "https://archive-api.open-meteo.com/v1/archive"


def _validate_parameters(
    location: str,
    latitude: float,
    longitude: float,
    start_date: str,
    end_date: str,
) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", location):
        raise ValueError("Location must contain only letters, numbers, '_' or '-'")
    start = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date)
    if start > end:
        raise ValueError("start_date must not be later than end_date")
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError("Invalid coordinates")


def _request_json(
    url: str,
    parameters: dict[str, str | float],
    timeout: float,
    retries: int,
    opener: Callable = urlopen,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict:
    request = Request(f"{url}?{urlencode(parameters)}", headers={"User-Agent": "retail-demand-forecasting/1.0"})
    last_error: Exception | None = None

    for attempt in range(1, retries + 1):
        try:
            with opener(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if "hourly" not in payload or "time" not in payload["hourly"]:
                raise ValueError("Open-Meteo response does not contain hourly data")
            return payload
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, ValueError) as error:
            last_error = error
            if attempt < retries:
                sleeper(float(attempt))

    raise RuntimeError(f"Open-Meteo request failed after {retries} attempts: {last_error}")


def load_weather(
    output_dir: Path,
    journal_path: Path,
    location: str,
    latitude: float,
    longitude: float,
    start_date: str,
    end_date: str,
    variables: tuple[str, ...] = ("temperature_2m", "precipitation"),
    timeout: float = 20,
    retries: int = 3,
    api_url: str = DEFAULT_API_URL,
    opener: Callable = urlopen,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict:
    _validate_parameters(location, latitude, longitude, start_date, end_date)
    if retries < 1:
        raise ValueError("retries must be at least 1")
    if not variables:
        raise ValueError("At least one weather variable is required")

    batch_id = ":".join(
        [location, f"{latitude:.4f}", f"{longitude:.4f}", start_date, end_date, ",".join(variables)]
    )
    output_path = output_dir / f"{location}_{start_date}_{end_date}.json"

    if output_path.exists() and journal.was_successful(journal_path, SOURCE, batch_id):
        attempt_id = journal.start_attempt(journal_path, SOURCE, batch_id, start_date, end_date)
        journal.finish_attempt(journal_path, attempt_id, "SKIPPED", file_count=1)
        return {"status": "SKIPPED", "path": output_path, "batch_id": batch_id}

    attempt_id = journal.start_attempt(journal_path, SOURCE, batch_id, start_date, end_date)
    try:
        payload = _request_json(
            api_url,
            {
                "latitude": latitude,
                "longitude": longitude,
                "start_date": start_date,
                "end_date": end_date,
                "hourly": ",".join(variables),
                "timezone": "auto",
            },
            timeout,
            retries,
            opener,
            sleeper,
        )
        output_dir.mkdir(parents=True, exist_ok=True)
        temporary_path = output_path.with_suffix(".json.tmp")
        temporary_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary_path, output_path)
        record_count = len(payload["hourly"]["time"])
        journal.finish_attempt(
            journal_path,
            attempt_id,
            "SUCCESS",
            record_count=record_count,
            file_count=1,
        )
        return {
            "status": "SUCCESS",
            "path": output_path,
            "batch_id": batch_id,
            "record_count": record_count,
        }
    except Exception as error:
        journal.finish_attempt(journal_path, attempt_id, "FAILED", file_count=0, error_text=str(error))
        raise
