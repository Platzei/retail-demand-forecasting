from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

from src.settings import data_directory

from .favorita import load_favorita_file
from .journal import recent_attempts
from .synthetic_sales import last_complete_week, load_through
from .weather import DEFAULT_API_URL, load_weather


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = data_directory() / "raw"
DEFAULT_JOURNAL = data_directory() / "ingestion_journal.sqlite3"


def _add_weather_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--location", default="quito")
    parser.add_argument("--latitude", type=float, default=-0.1807)
    parser.add_argument("--longitude", type=float, default=-78.4678)
    parser.add_argument("--start-date", help="Defaults to Monday of the last completed week")
    parser.add_argument("--end-date", help="Defaults to Sunday of the last completed week")
    parser.add_argument("--variables", default="temperature_2m,precipitation")
    parser.add_argument("--timeout", type=float, default=20)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--api-url", default=DEFAULT_API_URL, help=argparse.SUPPRESS)


def _print_result(source: str, result: dict) -> None:
    details = f"{source}: {result['status']}"
    if result.get("path"):
        details += f" -> {result['path']}"
    if result.get("record_count") is not None:
        details += f" ({result['record_count']} records)"
    print(details)


def _run_weather(args: argparse.Namespace) -> None:
    last_sunday = last_complete_week()
    result = load_weather(
        output_dir=DEFAULT_DATA_DIR / "weather",
        journal_path=DEFAULT_JOURNAL,
        location=args.location,
        latitude=args.latitude,
        longitude=args.longitude,
        start_date=args.start_date or (last_sunday - timedelta(days=6)).isoformat(),
        end_date=args.end_date or last_sunday.isoformat(),
        variables=tuple(item.strip() for item in args.variables.split(",") if item.strip()),
        timeout=args.timeout,
        retries=args.retries,
        api_url=args.api_url,
    )
    _print_result("Open-Meteo", result)


def _run_favorita(args: argparse.Namespace) -> None:
    result = load_favorita_file(
        file_name=args.file,
        output_dir=DEFAULT_DATA_DIR / "favorita",
        journal_path=DEFAULT_JOURNAL,
    )
    _print_result("Favorita", result)


def _run_sales(args: argparse.Namespace) -> None:
    results = load_through(
        output_dir=DEFAULT_DATA_DIR / "synthetic_sales",
        journal_path=DEFAULT_JOURNAL,
        start=date.fromisoformat(args.start),
        through=date.fromisoformat(args.through) if args.through else None,
    )
    successful = sum(result["status"] == "SUCCESS" for result in results)
    skipped = sum(result["status"] == "SKIPPED" for result in results)
    print(f"Synthetic sales: {successful} SUCCESS, {skipped} SKIPPED")


def _show_journal(args: argparse.Namespace) -> None:
    rows = recent_attempts(DEFAULT_JOURNAL, args.limit)
    if not rows:
        print("Journal is empty")
        return
    for row in rows:
        count = row["record_count"] if row["record_count"] is not None else row["file_count"]
        message = (
            f"{row['started_at']} | {row['source']} | {row['status']} | "
            f"{row['batch_id']} | count={count}"
        )
        if row["error_text"]:
            message += f" | error={row['error_text']}"
        print(message)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Download raw project data")
    subparsers = parser.add_subparsers(dest="command", required=True)

    weather_parser = subparsers.add_parser("weather", help="Download Open-Meteo data")
    _add_weather_arguments(weather_parser)
    weather_parser.set_defaults(handler=_run_weather)

    favorita_parser = subparsers.add_parser("favorita", help="Download one Favorita competition file")
    favorita_parser.add_argument("--file", default="stores.csv.7z")
    favorita_parser.set_defaults(handler=_run_favorita)

    sales_parser = subparsers.add_parser("sales", help="Generate completed weeks of synthetic sales")
    sales_parser.add_argument("--start", default="2024-01-01")
    sales_parser.add_argument("--through", help="Last included date, YYYY-MM-DD")
    sales_parser.set_defaults(handler=_run_sales)

    all_parser = subparsers.add_parser("all", help="Run both source loaders")
    _add_weather_arguments(all_parser)
    all_parser.add_argument("--file", default="stores.csv.7z")
    all_parser.add_argument("--start", default="2024-01-01")
    all_parser.add_argument("--through")

    journal_parser = subparsers.add_parser("journal", help="Show recent ingestion attempts")
    journal_parser.add_argument("--limit", type=int, default=20)
    journal_parser.set_defaults(handler=_show_journal)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.command != "all":
        try:
            args.handler(args)
            return 0
        except Exception as error:
            print(f"FAILED: {error}")
            return 1

    failed = False
    for loader in (_run_sales, _run_weather):
        try:
            loader(args)
        except Exception as error:
            failed = True
            print(f"FAILED: {error}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
