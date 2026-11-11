# Установка и запуск

Требуется Python 3.10 или новее. Команды выполняются из корня репозитория.

## Установка

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-lock.txt
```

## Полный запуск

`requirements.txt` перечисляет основные зависимости, `requirements-lock.txt` фиксирует весь проверенный набор, включая транзитивные пакеты. Тесты также запускаются в GitHub Actions на Windows и Linux.

```powershell
python -m src.run update
python -m src.run serve
```

Интерфейс доступен по адресу `http://localhost:8501`. Сервер останавливается сочетанием `Ctrl+C` в терминале.

Загрузка источников требует интернета. После подготовки данных интерфейс работает локально. Для обработки и прогноза без загрузки используется `python -m src.run prepare`. Команда `update` запускает весь конвейер, `status` показывает состояние. Интерфейс перечитывает результаты каждые 30 секунд, но сам конвейер не запускает. После обновления исходного кода сервер перезапускается.

Настройки `config/project.json` задают начало продаж, координаты, глубину погодной загрузки и параметры HTTP. По умолчанию единый конвейер получает последние 12 завершённых недель погоды, каждую отдельной порцией. Результаты и длительность запусков сохраняются в `data/pipeline_runs.jsonl`. Одновременный запуск второго конвейера завершается с сообщением о блокировке; после завершения или аварии процесса системная блокировка освобождается автоматически.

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
| `config/project.json` | Параметры источников и глубина погодной загрузки |
| `config/forecasting.json` | Окно среднего и размеры периодов проверки |
| `data/raw/synthetic_sales` | Ежедневные продажи в CSV |
| `data/raw/weather` | Ответы Open-Meteo в JSON |
| `data/ingestion_journal.sqlite3` | Журнал попыток загрузки |
| `data/processed/retail.sqlite3` | Справочники, очищенные данные и витрины |
| `data/processed/weekly_sales.csv` | Экспорт недельной витрины |
| `data/processed/forecast.json` | Метрики, проверочные прогнозы и прогноз следующей недели |

Команды обработки и прогнозирования принимают параметры путей к базе и настройкам. На вход прогнозирования по умолчанию требуется не менее 28 полных недель подряд для категории.

Каталог рабочих данных задаётся переменной окружения `PAS_DATA_DIR`. Единый конвейер также принимает параметр `--data-dir`:

```powershell
$env:PAS_DATA_DIR = Join-Path $env:LOCALAPPDATA 'retail-demand-forecasting\data'
python -m src.run update
python -m src.run serve
```

Для отдельного каталога данные загружаются заново; сохранённая ранее история автоматически не переносится.

## Дополнительный архив Favorita

Для скачивания требуется учётная запись Kaggle, принятие правил соревнования и настройка официального CLI: файл `%USERPROFILE%\.kaggle\kaggle.json` либо переменные `KAGGLE_USERNAME` и `KAGGLE_KEY` из `.env.example`.

```powershell
python -m src.ingestion.run favorita --file stores.csv.7z
```

Архив скачивается отдельно и не включается в витрину моделируемой сети. Большой `train.csv.7z` автоматически не загружается. Токены и `.env` исключены из Git.

## Материалы проекта

Итоговый отчёт находится в `deliverables/report.docx` и `deliverables/report.pdf`. Его текстовый источник — `docs/report.md`, сборщик — `tools/build_report.py` с зависимостью python-docx. Титульный лист задан в `docs/report-title.docx`. Команда `powershell -File tools/export_report.ps1` обновляет оглавление в Microsoft Word и сохраняет PDF. Презентация PowerPoint находится в `deliverables/presentation.pptx`, просмотр слайдов — в `docs/presentation.md`, порядок демонстрации — в `docs/defense.md`.
