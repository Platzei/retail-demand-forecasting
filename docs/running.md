# Установка и запуск

Требуется Python 3.10 или новее. Команды выполняются из корня репозитория.

## Установка

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Полный запуск

```powershell
python -m src.ingestion.run all
python -m src.processing.run build
python -m src.forecasting.run build
python -m streamlit run src/dashboard/app.py --server.address 127.0.0.1 --browser.gatherUsageStats false
```

Интерфейс доступен по адресу `http://localhost:8501`. Сервер останавливается сочетанием `Ctrl+C` в терминале.

Загрузка источников требует интернета. После подготовки данных интерфейс и повторный расчёт прогноза работают локально. Для обновления выполняются те же три команды загрузки, обработки и прогнозирования. Интерфейс перечитывает результаты каждые 30 секунд, но сам эти процессы не запускает.

Исходные данные, SQLite-базы и результаты расчётов исключены из Git и создаются на каждом компьютере отдельно.

## Отдельные команды

```powershell
python -m src.ingestion.run sales
python -m src.ingestion.run weather
python -m src.ingestion.run journal
python -m src.processing.run summary
python -m src.forecasting.run summary
python -m unittest discover -s tests -v
```

По умолчанию продажи создаются с 1 января 2024 года по последнюю завершённую неделю, погода загружается только за последнюю завершённую неделю. Пример загрузки погоды за отдельный период:

```powershell
python -m src.ingestion.run weather --start-date 2026-10-05 --end-date 2026-10-11
```

Параметры команд доступны через `--help`. Периоды с конфликтующими погодными наблюдениями нельзя объединять без проверки исходных файлов.

## Конфигурация и результаты

| Расположение | Содержимое |
| --- | --- |
| `config/references.json` | Города, магазины, категории и альтернативные обозначения |
| `config/forecasting.json` | Окно среднего и размеры периодов проверки |
| `data/raw/synthetic_sales` | Ежедневные продажи в CSV |
| `data/raw/weather` | Ответы Open-Meteo в JSON |
| `data/ingestion_journal.sqlite3` | Журнал попыток загрузки |
| `data/processed/retail.sqlite3` | Справочники, очищенные данные и витрины |
| `data/processed/weekly_sales.csv` | Экспорт недельной витрины |
| `data/processed/forecast.json` | Метрики, проверочные прогнозы и прогноз следующей недели |

Команды обработки и прогнозирования принимают параметры путей к базе и настройкам. На вход прогнозирования по умолчанию требуется не менее 28 полных недель подряд для категории.

## Дополнительный архив Favorita

Для скачивания требуется учётная запись Kaggle, принятие правил соревнования и настройка официального CLI: файл `%USERPROFILE%\.kaggle\kaggle.json` либо переменные `KAGGLE_USERNAME` и `KAGGLE_KEY` из `.env.example`.

```powershell
python -m src.ingestion.run favorita --file stores.csv.7z
```

Архив скачивается отдельно и не включается в витрину моделируемой сети. Большой `train.csv.7z` автоматически не загружается. Токены и `.env` исключены из Git.

## Файлы OneDrive

Журнал SQLite и входные файлы должны быть доступны локально. Если файл остался только в облаке, чтение может завершиться ошибкой `disk I/O error` или `Invalid argument`. Локальную копию можно закрепить командами:

```powershell
attrib +P -U "data\ingestion_journal.sqlite3"
attrib +P -U "data\processed\*"
attrib +P -U "data\raw\synthetic_sales\*.csv"
attrib +P -U "data\raw\weather\*.json"
```

Для соответствующих папок также доступен пункт OneDrive «Всегда сохранять на этом устройстве». После загрузки файлов повторяется полный запуск. Перед восстановлением повреждённой базы сохраняется резервная копия; журнал не удаляется для обхода ошибки.
