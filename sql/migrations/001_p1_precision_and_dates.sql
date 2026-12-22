-- P1: 数值精度与日期类型升级（适用于已按旧版 init_postgres.sql 初始化的数据库）
-- 执行方式：psql "$DATABASE_URL" -f sql/migrations/001_p1_precision_and_dates.sql

BEGIN;

ALTER TABLE portfolio
    ALTER COLUMN cost_price TYPE NUMERIC(18, 4) USING cost_price::NUMERIC(18, 4);

ALTER TABLE monitor_stocks
    ALTER COLUMN reasonable_pe_min TYPE NUMERIC(10, 4) USING reasonable_pe_min::NUMERIC(10, 4),
    ALTER COLUMN reasonable_pe_max TYPE NUMERIC(10, 4) USING reasonable_pe_max::NUMERIC(10, 4);

ALTER TABLE monitor_data_cache
    ALTER COLUMN current_price TYPE NUMERIC(18, 6) USING current_price::NUMERIC(18, 6),
    ALTER COLUMN ema144 TYPE NUMERIC(18, 6) USING ema144::NUMERIC(18, 6),
    ALTER COLUMN ema188 TYPE NUMERIC(18, 6) USING ema188::NUMERIC(18, 6),
    ALTER COLUMN ema5 TYPE NUMERIC(18, 6) USING ema5::NUMERIC(18, 6),
    ALTER COLUMN ema10 TYPE NUMERIC(18, 6) USING ema10::NUMERIC(18, 6),
    ALTER COLUMN ema20 TYPE NUMERIC(18, 6) USING ema20::NUMERIC(18, 6),
    ALTER COLUMN ema30 TYPE NUMERIC(18, 6) USING ema30::NUMERIC(18, 6),
    ALTER COLUMN ema60 TYPE NUMERIC(18, 6) USING ema60::NUMERIC(18, 6),
    ALTER COLUMN ema7 TYPE NUMERIC(18, 6) USING ema7::NUMERIC(18, 6),
    ALTER COLUMN ema21 TYPE NUMERIC(18, 6) USING ema21::NUMERIC(18, 6),
    ALTER COLUMN ema42 TYPE NUMERIC(18, 6) USING ema42::NUMERIC(18, 6),
    ALTER COLUMN eps_forecast TYPE NUMERIC(18, 6) USING eps_forecast::NUMERIC(18, 6);

ALTER TABLE monitor_data_cache
    DROP CONSTRAINT IF EXISTS monitor_data_cache_eps_forecast_check;

ALTER TABLE stock_kline_data
    ALTER COLUMN date TYPE DATE USING date::DATE,
    ALTER COLUMN open TYPE NUMERIC(18, 4) USING open::NUMERIC(18, 4),
    ALTER COLUMN close TYPE NUMERIC(18, 4) USING close::NUMERIC(18, 4),
    ALTER COLUMN high TYPE NUMERIC(18, 4) USING high::NUMERIC(18, 4),
    ALTER COLUMN low TYPE NUMERIC(18, 4) USING low::NUMERIC(18, 4),
    ALTER COLUMN volume TYPE BIGINT USING volume::BIGINT,
    ALTER COLUMN amount TYPE NUMERIC(20, 4) USING amount::NUMERIC(20, 4);

ALTER TABLE kline_update_log
    ALTER COLUMN update_date TYPE DATE USING update_date::DATE;

ALTER TABLE eps_cache
    ALTER COLUMN eps_value TYPE NUMERIC(18, 6) USING eps_value::NUMERIC(18, 6);

DROP TABLE IF EXISTS industry_board_history;

COMMIT;
