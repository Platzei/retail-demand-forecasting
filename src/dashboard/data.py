from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from src.forecasting.pipeline import read_result


def read_forecast(output: Path, sales: pd.DataFrame) -> dict:
    return read_result(output, sales.to_dict("records"))


def read_marts(database: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    if not database.exists():
        raise ValueError("Витрины ещё не подготовлены. Выполните команду обработки данных.")
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        # Both dashboards read the same committed snapshot, even during a rebuild.
        connection.execute("BEGIN")
        sales = pd.read_sql_query(
            """SELECT m.*, c.name AS category_name
               FROM mart_weekly_sales m JOIN dim_category c USING (category_id)
               ORDER BY week_start, category_id""", connection)
        attempts = pd.read_sql_query("SELECT * FROM mart_load_attempts ORDER BY attempt_id DESC", connection)
        refresh = connection.execute("SELECT refreshed_at, journal_available FROM mart_refresh").fetchone()
        state = None
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name='mart_pipeline_state'").fetchone():
            states = pd.read_sql_query("SELECT * FROM mart_pipeline_state", connection)
            if not states.empty:
                state = states.iloc[0].to_dict()
        governance = None
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name='processing_runs'").fetchone():
            runs = pd.read_sql_query("SELECT * FROM processing_runs ORDER BY started_at DESC LIMIT 20", connection)
            active = connection.execute("SELECT run_id FROM mart_refresh").fetchone()
            latest = runs.iloc[0]["run_id"] if not runs.empty else ""
            active_id = active[0] if active else ""
            governance = {
                "runs": runs, "active_run": active_id,
                "checks": pd.read_sql_query("SELECT * FROM quality_results WHERE run_id=? ORDER BY check_name",
                                            connection, params=(latest,)),
                "lineage": pd.read_sql_query(
                    """SELECT l.*, s.sha256, s.source FROM lineage_weekly_sales l
                       JOIN source_files s USING(run_id,source_path) WHERE l.run_id=?
                       ORDER BY week_start DESC,category_id,source_path""", connection, params=(active_id,)),
                "history": pd.read_sql_query("SELECT * FROM category_history ORDER BY version_id DESC", connection),
            }
    sales["week_start"] = pd.to_datetime(sales["week_start"])
    for field in ("started_at", "finished_at"):
        attempts[field] = pd.to_datetime(attempts[field], utc=True)
    metadata = {"refreshed_at": refresh[0], "journal_available": bool(refresh[1])} if refresh else {}
    metadata["pipeline"] = state
    if state:
        metadata["journal_available"] = bool(state["journal_available"]) or not attempts.empty
    metadata["governance"] = governance
    return sales, attempts, metadata


def filter_sales(sales: pd.DataFrame, start, end, categories: list[str]) -> pd.DataFrame:
    return sales.loc[sales["week_start"].between(pd.Timestamp(start), pd.Timestamp(end))
                     & sales["category_name"].isin(categories)].copy()


def sales_metrics(sales: pd.DataFrame) -> dict:
    if sales.empty:
        return {"total": 0, "latest": None, "latest_units": 0, "change_percent": None}
    latest = sales["week_start"].max()
    current = sales.loc[sales["week_start"] == latest]
    previous = sales.loc[sales["week_start"] == latest - pd.Timedelta(weeks=1)]
    change = None
    # A gap, incomplete week or different category coverage is not a valid comparison.
    comparable = (not previous.empty and set(current["category_id"]) == set(previous["category_id"])
                  and current["sales_complete"].all() and previous["sales_complete"].all())
    previous_units = int(previous["unit_sales"].sum())
    current_units = int(current["unit_sales"].sum())
    if comparable and previous_units > 0:
        change = 100 * (current_units - previous_units) / previous_units
    return {"total": int(sales["unit_sales"].sum()), "latest": latest,
            "latest_units": current_units, "change_percent": change}


def filter_attempts(attempts: pd.DataFrame, start, end,
                    sources: list[str], statuses: list[str]) -> pd.DataFrame:
    if attempts.empty:
        return attempts.copy()
    days = attempts["started_at"].dt.date
    return attempts.loc[days.between(start, end) & attempts["source"].isin(sources)
                        & attempts["status"].isin(statuses)].copy()
