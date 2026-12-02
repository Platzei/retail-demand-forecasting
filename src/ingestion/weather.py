from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import journal


SOURCE = "open_meteo"
DEFAULT_API_URL = "https://archive-api.open-meteo.com/v1/archive"
VARIABLES = ("temperature_2m", "precipitation")
TIMEZONE = "America/Guayaquil"


def archive_sunday(today: date | None = None) -> date:
    cutoff = (today or date.today()) - timedelta(days=5)
    return cutoff - timedelta(days=(cutoff.weekday() + 1) % 7)


def weather_directory(root: Path, location: str, latitude: float, longitude: float,
                      variables=VARIABLES, api_url=DEFAULT_API_URL) -> Path:
    # Keep the original raw layout for the project's Quito series.
    if (location, latitude, longitude, set(variables), api_url) == (
            "quito", -0.1807, -78.4678, set(VARIABLES), DEFAULT_API_URL):
        return root
    profile = json.dumps([location, latitude, longitude, sorted(variables), api_url, TIMEZONE])
    return root / hashlib.sha256(profile.encode()).hexdigest()


def configured_weather_directory(raw_dir: Path, config: dict) -> Path:
    return weather_directory(raw_dir / "weather", config.get("location", "quito"),
                             config.get("latitude", -0.1807), config.get("longitude", -78.4678),
                             api_url=config.get("weather_api_url", DEFAULT_API_URL))


def validate_response(payload: dict, start: date, end: date, variables: tuple[str, ...]) -> None:
    if not isinstance(payload, dict) or payload.get("timezone") != TIMEZONE:
        raise ValueError("Unexpected timezone for Quito weather")
    hourly, units = payload.get("hourly"), payload.get("hourly_units")
    if not isinstance(hourly, dict) or not isinstance(units, dict):
        raise ValueError("Missing hourly arrays or units")
    hours = 24 * ((end - start).days + 1)
    first = datetime.combine(start, datetime.min.time())
    times = hourly.get("time")
    if not isinstance(times, list) or len(times) != hours or any(
            stamp != (first + timedelta(hours=i)).isoformat(timespec="minutes")
            for i, stamp in enumerate(times)):
        raise ValueError(f"Incomplete or unordered hourly timestamps: expected {hours} hours from {start}")
    for name in variables:
        values = hourly.get(name)
        expected_unit = {"temperature_2m": "°C", "precipitation": "mm"}.get(name)
        if not units.get(name) or (expected_unit and units[name] != expected_unit):
            raise ValueError(f"Unexpected units for {name}")
        if not isinstance(values, list) or len(values) != hours:
            raise ValueError(f"Incomplete hourly array: {name}")
        for value in values:
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"Missing or invalid hourly observation: {name}")
            if ((name == "precipitation" and not 0 <= value <= 500)
                    or (name == "temperature_2m" and not -90 <= value <= 60)):
                raise ValueError(f"Weather observation outside accepted range: {name}")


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


def _request_json(url: str, parameters: dict, timeout: float, opener: Callable) -> dict:
    request = Request(f"{url}?{urlencode(parameters)}", headers={"User-Agent": "retail-demand-forecasting/1.0"})
    with opener(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def load_weather(
    output_dir: Path,
    journal_path: Path,
    location: str,
    latitude: float,
    longitude: float,
    start_date: str,
    end_date: str,
    variables: tuple[str, ...] = VARIABLES,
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

    variables = tuple(sorted(set(variables)))
    parameters = {"latitude": latitude, "longitude": longitude, "start_date": start_date,
                  "end_date": end_date, "hourly": ",".join(variables), "timezone": TIMEZONE}
    batch_id = f"{location}:{api_url}?{urlencode(parameters)}"
    directory = weather_directory(output_dir, location, latitude, longitude, variables, api_url)
    output_path = directory / f"{location}_{start_date}_{end_date}.json"
    start, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
    attempt_id = journal.start_attempt(journal_path, SOURCE, batch_id, start_date, end_date)
    try:
        if output_path.exists() and journal.was_successful(journal_path, SOURCE, batch_id):
            try:
                validate_response(json.loads(output_path.read_bytes()), start, end, variables)
            except (ValueError, UnicodeError):
                pass  # Repair incomplete or damaged cached files on the next request.
            else:
                journal.finish_attempt(journal_path, attempt_id, "SKIPPED", file_count=1)
                return {"status": "SKIPPED", "path": output_path, "batch_id": batch_id}
        for number in range(1, retries + 1):
            try:
                payload = _request_json(api_url, parameters, timeout, opener)
                break
            except (OSError, ValueError) as error:
                if number == retries or isinstance(error, HTTPError) and 400 <= error.code < 500 and error.code != 429:
                    raise RuntimeError(f"Open-Meteo request failed on attempt {number}: {error}") from error
                journal.finish_attempt(journal_path, attempt_id, "FAILED", file_count=0, error_text=str(error))
                delay = (error.headers.get("Retry-After") if isinstance(error, HTTPError) and error.headers else None)
                if delay and delay.isdecimal() and int(delay) > 60:
                    raise RuntimeError(f"Open-Meteo rate limit: retry after {delay} seconds") from error
                sleeper(int(delay) if delay and delay.isdecimal() else 2 ** (number - 1))
                attempt_id = journal.start_attempt(journal_path, SOURCE, batch_id, start_date, end_date)
        validate_response(payload, start, end, variables)
        directory.mkdir(parents=True, exist_ok=True)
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
