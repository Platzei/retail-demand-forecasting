from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from src.dashboard.data import filter_attempts, filter_sales, read_forecast, read_marts, sales_metrics
from src.forecasting.models import MODEL_NAMES


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATABASE = PROJECT_ROOT / "data" / "processed" / "retail.sqlite3"
FORECAST = PROJECT_ROOT / "data" / "processed" / "forecast.json"
SOURCE_NAMES = {"synthetic_sales": "Синтетические продажи", "open_meteo": "Open-Meteo",
                "favorita": "Архив Favorita"}
STATUS_NAMES = {"SUCCESS": "Успешно", "SKIPPED": "Пропущено", "FAILED": "Ошибка", "RUNNING": "Выполняется"}


def _count(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def show_sales(sales: pd.DataFrame) -> None:
    st.subheader("Динамика продаж по категориям")
    st.caption("Для специалиста по планированию запасов. Продажи синтетические; объём — в единицах товара.")
    if sales.empty:
        st.info("В витрине пока нет продаж.")
        return
    left, right = st.columns([1, 2])
    with left:
        period = st.selectbox("Период продаж", ["Последние 26 недель", "Последние 12 недель",
                                               "Вся история", "Свой период"], key="sales_period")
    with right:
        categories = st.multiselect("Товарные категории", sorted(sales["category_name"].unique()),
                                    default=sorted(sales["category_name"].unique()), key="categories")
    first, last = sales["week_start"].min().date(), sales["week_start"].max().date()
    if period == "Свой период":
        selected = st.date_input("Недели по дате понедельника", value=(first, last),
                                 min_value=first, max_value=last, key="sales_dates")
        if len(selected) != 2:
            st.info("Выберите начало и конец периода.")
            return
        start, end = selected
    else:
        weeks = {"Последние 26 недель": 26, "Последние 12 недель": 12}.get(period)
        start, end = (max(first, last - timedelta(weeks=weeks - 1)) if weeks else first), last
    selected = filter_sales(sales, start, end, categories)
    if selected.empty:
        st.info("Для выбранных категорий и периода нет данных.")
        return
    metrics = sales_metrics(selected)
    total, recent, change = st.columns(3)
    total.metric("Продажи за выбранный период, шт.", _count(metrics["total"]))
    recent.metric("Последняя неделя, шт.", _count(metrics["latest_units"]))
    growth = metrics["change_percent"]
    change.metric("К предыдущей неделе", f"{growth:+.1f}%" if growth is not None else "Нет сравнения")
    st.caption(f"Последняя неделя начинается {metrics['latest']:%d.%m.%Y}. "
               "Сравнение доступно для двух соседних полных недель с одинаковым набором категорий.")
    incomplete = selected.loc[selected["sales_complete"] == 0, "week_start"].nunique()
    if incomplete:
        st.warning(f"Неполных недель продаж в выборке: {incomplete}. Суммы содержат только имеющиеся записи.")
    trend, comparison = st.columns([2, 1])
    with trend:
        st.write("Как менялись недельные продажи?")
        series = selected.pivot(index="week_start", columns="category_name", values="unit_sales")
        series = series.reindex(pd.date_range(series.index.min(), series.index.max(), freq="W-MON"))
        st.line_chart(series, x_label="Неделя", y_label="Продажи, шт.", height=290)
    with comparison:
        st.write("Какие категории дали больший объём за период?")
        totals = selected.groupby("category_name")["unit_sales"].sum().sort_values(ascending=False)
        st.bar_chart(totals.rename_axis("Категория").rename("Продажи, шт."),
                     horizontal=True, sort=False, height=290)
    weather = selected.drop_duplicates("week_start")
    st.caption(f"Полная погода доступна для {int(weather['weather_complete'].sum())} "
               f"из {len(weather)} выбранных недель. Пустые значения не означают нулевые осадки.")
    st.write("Какие значения лежат в основе графиков?")
    table = selected.sort_values(["week_start", "category_name"], ascending=[False, True])
    table = table[["week_start", "category_name", "unit_sales", "sales_complete",
                   "temperature_mean_c", "precipitation_sum_mm", "weather_complete"]].rename(columns={
        "week_start": "Неделя с", "category_name": "Категория", "unit_sales": "Продажи, шт.",
        "sales_complete": "Продажи полные", "temperature_mean_c": "Температура, °C",
        "precipitation_sum_mm": "Осадки, мм", "weather_complete": "Погода полная"})
    table["Неделя с"] = table["Неделя с"].dt.date
    for field in ("Продажи полные", "Погода полная"):
        table[field] = table[field].astype(bool)
    st.dataframe(table, hide_index=True, width="stretch", height=300)
    st.download_button("Скачать выбранные продажи (CSV)", table.to_csv(index=False).encode("utf-8-sig"),
                       file_name="sales_selection.csv", mime="text/csv")


def show_forecasts(sales: pd.DataFrame) -> None:
    st.subheader("Прогноз продаж на следующую неделю")
    st.caption("Сравнение двух простых моделей на синтетических продажах. Горизонт — одна неделя.")
    try:
        result = read_forecast(FORECAST, sales)
    except (OSError, ValueError) as error:
        st.info(str(error))
        st.code("python -m src.forecasting.run build", language="powershell")
        return
    for row in result["series"]:
        if "reason" in row:
            st.warning(f"{row['category_name']}: {row['reason']}")
    if not result["forecasts"]:
        st.info("Для расчёта и проверки моделей пока недостаточно полной истории продаж.")
        return
    forecasts = pd.DataFrame(result["forecasts"])
    names = sorted(forecasts["category_name"].unique())
    categories = st.multiselect("Категории прогноза", names, default=names, key="forecast_categories")
    forecasts = forecasts.loc[forecasts["category_name"].isin(categories)].copy()
    if forecasts.empty:
        st.info("Выберите хотя бы одну категорию прогноза.")
        return
    target = date.fromisoformat(forecasts.iloc[0]["week_start"])
    st.caption(f"Прогноз на {target:%d.%m.%Y} — {target + timedelta(days=6):%d.%m.%Y}. "
               f"Продажи известны по неделю с {date.fromisoformat(result['data_through']):%d.%m.%Y}.")
    if target < date.today() - timedelta(days=date.today().weekday()):
        st.warning("История продаж отстаёт от текущей даты. Прогноз относится к указанной неделе.")
    st.write("Какой объём продаж ожидать по категориям?")
    table = forecasts[["category_name", "predicted", "model"]].copy()
    table["model"] = table["model"].map(MODEL_NAMES)
    table = table.rename(columns={"category_name": "Категория", "predicted": "Прогноз, шт.", "model": "Модель"})
    st.dataframe(table.round(2), hide_index=True, width="stretch")
    download = table.copy()
    download.insert(0, "Неделя с", target.isoformat())
    st.download_button("Скачать прогноз (CSV)", download.to_csv(index=False).encode("utf-8-sig"),
                       file_name="weekly_forecast.csv", mime="text/csv")
    st.write("Насколько ошибались модели на отложенных неделях?")
    st.caption("Модель выбрана по MAE на валидации. Тест в выборе не участвует. "
               "На каждом шаге используются только продажи предыдущих недель.")
    split_label = st.radio("Период проверки", ["Тест", "Валидация"], horizontal=True, key="forecast_split")
    split = "test" if split_label == "Тест" else "validation"
    scores = pd.DataFrame(result["metrics"])
    scores = scores.loc[scores["category_name"].isin(categories) & (scores["split"] == split)]
    scores = scores[["category_name", "model", "mae", "rmse", "wape_percent", "selected"]].copy()
    scores["model"] = scores["model"].map(MODEL_NAMES)
    scores = scores.rename(columns={"category_name": "Категория", "model": "Модель", "mae": "MAE, шт.",
                                    "rmse": "RMSE, шт.", "wape_percent": "WAPE, %", "selected": "Выбрана"})
    st.dataframe(scores.round(2), hide_index=True, width="stretch")
    st.caption("MAE — средняя абсолютная ошибка в единицах товара. RMSE сильнее учитывает большие ошибки. "
               "WAPE — сумма абсолютных ошибок относительно объёма продаж; при нулевом объёме не определена. "
               "Меньше — лучше. Эти ошибки не являются гарантией для будущей недели.")
    category = st.selectbox("Категория для проверки прогноза", sorted(categories), key="forecast_detail")
    info = next(row for row in result["series"] if row["category_name"] == category)
    start, end = info[f"{split}_start"], info[f"{split}_end"]
    st.caption(f"Проверка по неделям с {start} по {end}. Полных недель подряд: {info['available_weeks']}; "
               f"ранних и неполных недель вне этого ряда: {info['excluded_weeks']}.")
    history = pd.DataFrame(result["backtest"])
    history = history.loc[(history["category_name"] == category) & (history["split"] == split)].copy()
    history["week_start"] = pd.to_datetime(history["week_start"])
    actual = history.drop_duplicates("week_start").set_index("week_start")["actual"].rename("Факт")
    predicted = history.pivot(index="week_start", columns="model", values="predicted").rename(columns=MODEL_NAMES)
    st.line_chart(pd.concat([actual, predicted], axis=1), x_label="Неделя", y_label="Продажи, шт.", height=290)
    st.caption(f"Скользящее среднее использует {result['config']['moving_average_window']} последние недели. "
               "Погода в моделях не используется: будущих наблюдений нет, а продажи генерируются независимо от неё.")


def show_operations(attempts: pd.DataFrame, metadata: dict) -> None:
    st.subheader("Состояние загрузок")
    st.caption("Для контроля работы загрузчиков: что загружено, что пропущено и где возникла ошибка. Время — UTC.")
    if not metadata.get("journal_available"):
        st.info("Журнал загрузок не найден при сборке витрины. Проверьте путь к журналу и повторите build.")
    if attempts.empty:
        st.info("В операционной витрине пока нет попыток загрузки.")
        return
    first, last = attempts["started_at"].min().date(), attempts["started_at"].max().date()
    period_col, source_col, status_col = st.columns(3)
    with period_col:
        period = st.selectbox("Период журнала", ["Последние 7 дней", "Последние 30 дней", "Весь журнал"],
                              key="attempt_period")
    with source_col:
        sources = st.multiselect("Источники", sorted(attempts["source"].unique()),
                                 default=sorted(attempts["source"].unique()),
                                 format_func=lambda name: SOURCE_NAMES.get(name, name), key="sources")
    with status_col:
        statuses = st.multiselect("Статусы", list(STATUS_NAMES), default=list(STATUS_NAMES),
                                  format_func=lambda name: STATUS_NAMES[name], key="statuses")
    days = {"Последние 7 дней": 7, "Последние 30 дней": 30}.get(period)
    start = max(first, last - timedelta(days=days - 1)) if days else first
    st.caption(f"Период попыток: {start:%d.%m.%Y} — {last:%d.%m.%Y}; отсчёт от последней записи журнала.")
    selected = filter_attempts(attempts, start, last, sources, statuses)
    if selected.empty:
        st.info("Для выбранных фильтров нет попыток загрузки.")
        return
    counts = selected["status"].value_counts()
    for column, (status, name) in zip(st.columns(4), STATUS_NAMES.items()):
        column.metric(name, _count(int(counts.get(status, 0))))
    st.write("Как распределены попытки по дням и результатам?")
    chart = selected.assign(day=selected["started_at"].dt.strftime("%Y-%m-%d"),
                            result=selected["status"].map(STATUS_NAMES))
    chart = chart.groupby(["day", "result"]).size().unstack(fill_value=0)
    st.bar_chart(chart, x_label="Дата попытки (UTC)", y_label="Число попыток", height=250)
    errors = selected.loc[selected["status"] == "FAILED"]
    if not errors.empty:
        st.warning(f"Ошибок в выборке: {len(errors)}. Текст ошибки приведён в таблице попыток ниже.")
    else:
        st.caption("В выбранных попытках нет ошибок FAILED.")
    st.write("Когда последний раз успешно получены данные каждого источника?")
    successful = attempts.loc[(attempts["status"] == "SUCCESS") & attempts["source"].isin(sources)]
    latest_success = successful.sort_values("attempt_id", ascending=False).drop_duplicates("source")
    if latest_success.empty:
        st.info("У выбранных источников нет успешных загрузок во всём журнале.")
    else:
        successful_table = _attempt_table(latest_success)
        successful_table["Данные по"] = latest_success["period_to"].to_numpy()
        st.dataframe(successful_table[["Источник", "Начало (UTC)", "Данные по", "Записей", "Файлов"]],
                     hide_index=True, width="stretch")
    st.caption("Последние успешные загрузки показаны по всему журналу для выбранных источников.")
    st.write("Какие порции обрабатывались и почему завершились ошибкой?")
    st.dataframe(_attempt_table(selected), hide_index=True, width="stretch", height=320)


def _attempt_table(attempts: pd.DataFrame) -> pd.DataFrame:
    table = attempts[["source", "batch_id", "started_at", "status", "record_count", "file_count",
                      "duration_seconds", "error_text"]].copy()
    table["source"] = table["source"].map(lambda value: SOURCE_NAMES.get(value, value))
    table["status"] = table["status"].map(STATUS_NAMES)
    table["started_at"] = table["started_at"].dt.strftime("%d.%m.%Y %H:%M:%S")
    return table.rename(columns={"source": "Источник", "batch_id": "Порция", "started_at": "Начало (UTC)",
                                 "status": "Результат", "record_count": "Записей", "file_count": "Файлов",
                                 "duration_seconds": "Длительность, с", "error_text": "Ошибка"})


@st.fragment(run_every="30s")
def dashboards() -> None:
    try:
        sales, attempts, metadata = read_marts(DATABASE)
    except (ValueError, sqlite3.Error, pd.errors.DatabaseError) as error:
        st.info("Подготовьте витрины или обновите их до текущей схемы.")
        st.code("python -m src.processing.run build", language="powershell")
        st.caption(str(error))
        return
    refreshed = metadata.get("refreshed_at")
    refreshed = pd.Timestamp(refreshed).strftime("%d.%m.%Y %H:%M:%S UTC") if refreshed else "неизвестно"
    st.caption(f"Витрины подготовлены: {refreshed}. Чтение обновляется каждые 30 секунд.")
    st.button("Перечитать витрины", key="refresh")
    sales_tab, operations_tab, forecast_tab = st.tabs(["Продажи", "Загрузки", "Прогноз"])
    with sales_tab:
        show_sales(sales)
    with operations_tab:
        show_operations(attempts, metadata)
    with forecast_tab:
        show_forecasts(sales)


st.set_page_config(page_title="Мониторинг розничных продаж", layout="wide")
st.title("Мониторинг розничных продаж")
dashboards()
