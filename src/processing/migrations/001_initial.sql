CREATE TABLE dim_city (
    city_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    timezone TEXT NOT NULL
);
CREATE TABLE dim_store (
    store_id TEXT PRIMARY KEY,
    city_id TEXT NOT NULL REFERENCES dim_city(city_id),
    latitude REAL NOT NULL,
    longitude REAL NOT NULL
);
CREATE TABLE dim_category (
    category_id TEXT PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE staging_sales_daily (
    sale_date TEXT NOT NULL,
    store_id TEXT NOT NULL REFERENCES dim_store(store_id),
    category_id TEXT NOT NULL REFERENCES dim_category(category_id),
    unit_sales INTEGER NOT NULL CHECK (unit_sales >= 0),
    PRIMARY KEY (sale_date, store_id, category_id)
);
CREATE TABLE staging_weather_hourly (
    city_id TEXT NOT NULL REFERENCES dim_city(city_id),
    observed_at TEXT NOT NULL,
    temperature_c REAL,
    precipitation_mm REAL CHECK (precipitation_mm >= 0),
    PRIMARY KEY (city_id, observed_at)
);
CREATE TABLE mart_weekly_sales (
    week_start TEXT NOT NULL,
    category_id TEXT NOT NULL REFERENCES dim_category(category_id),
    unit_sales INTEGER NOT NULL,
    store_count INTEGER NOT NULL,
    sales_records INTEGER NOT NULL,
    sales_complete INTEGER NOT NULL CHECK (sales_complete IN (0, 1)),
    temperature_mean_c REAL,
    precipitation_sum_mm REAL,
    weather_hours INTEGER NOT NULL,
    weather_complete INTEGER NOT NULL CHECK (weather_complete IN (0, 1)),
    PRIMARY KEY (week_start, category_id)
);
