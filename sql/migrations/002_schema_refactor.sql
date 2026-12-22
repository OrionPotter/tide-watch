-- Tidewatch 数据库结构重构（适用于旧版 init_postgres.sql 或已执行 001 的数据库）
-- 包含 001 的类型升级，并统一股票代码、布尔字段、约束、外键、索引和遗留对象
-- 执行方式：psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f sql/migrations/002_schema_refactor.sql

BEGIN;

-- 1. 移除依赖待升级列的旧视图和遗留对象
DROP VIEW IF EXISTS portfolio_summary;
DROP VIEW IF EXISTS monitor_stocks_summary;
DROP VIEW IF EXISTS latest_kline_update;

DROP TABLE IF EXISTS custom_portfolio_holdings CASCADE;
DROP TABLE IF EXISTS custom_portfolios CASCADE;
DROP TABLE IF EXISTS prompt_assets CASCADE;
DROP TABLE IF EXISTS xueqiu_cubes CASCADE;
DROP TABLE IF EXISTS alerts CASCADE;
DROP TABLE IF EXISTS industry_board_history CASCADE;

-- 2. 移除旧的分散式 updated_at 触发器函数
DROP TRIGGER IF EXISTS trigger_update_portfolio_updated_at ON portfolio;
DROP TRIGGER IF EXISTS trigger_update_monitor_stocks_updated_at ON monitor_stocks;
DROP TRIGGER IF EXISTS trigger_update_stock_kline_data_updated_at ON stock_kline_data;
DROP TRIGGER IF EXISTS trigger_update_stock_list_updated_at ON stock_list;

DROP FUNCTION IF EXISTS update_portfolio_updated_at();
DROP FUNCTION IF EXISTS update_monitor_stocks_updated_at();
DROP FUNCTION IF EXISTS update_stock_kline_data_updated_at();
DROP FUNCTION IF EXISTS update_stock_list_updated_at();
DROP FUNCTION IF EXISTS update_xueqiu_cubes_updated_at();

-- 3. 移除依赖旧列类型的 CHECK 约束，再升级列类型
ALTER TABLE portfolio
    DROP CONSTRAINT IF EXISTS portfolio_cost_price_check,
    DROP CONSTRAINT IF EXISTS portfolio_shares_check;

ALTER TABLE monitor_stocks
    DROP CONSTRAINT IF EXISTS monitor_stocks_enabled_check,
    DROP CONSTRAINT IF EXISTS monitor_stocks_reasonable_pe_min_check,
    DROP CONSTRAINT IF EXISTS monitor_stocks_reasonable_pe_max_check,
    DROP CONSTRAINT IF EXISTS chk_pe_range;

ALTER TABLE monitor_data_cache
    DROP CONSTRAINT IF EXISTS monitor_data_cache_current_price_check,
    DROP CONSTRAINT IF EXISTS monitor_data_cache_eps_forecast_check;

ALTER TABLE stock_kline_data
    DROP CONSTRAINT IF EXISTS stock_kline_data_open_check,
    DROP CONSTRAINT IF EXISTS stock_kline_data_close_check,
    DROP CONSTRAINT IF EXISTS stock_kline_data_high_check,
    DROP CONSTRAINT IF EXISTS stock_kline_data_low_check,
    DROP CONSTRAINT IF EXISTS stock_kline_data_volume_check,
    DROP CONSTRAINT IF EXISTS stock_kline_data_amount_check,
    DROP CONSTRAINT IF EXISTS chk_ohlc_valid;

ALTER TABLE analysis_reports
    DROP CONSTRAINT IF EXISTS analysis_reports_code_check,
    DROP CONSTRAINT IF EXISTS analysis_reports_report_type_check,
    DROP CONSTRAINT IF EXISTS analysis_reports_financial_period_count_check;

ALTER TABLE trade_recaps
    DROP CONSTRAINT IF EXISTS trade_recaps_stock_name_check;

ALTER TABLE portfolio
    ALTER COLUMN cost_price TYPE NUMERIC(18, 4) USING cost_price::NUMERIC(18, 4),
    ALTER COLUMN shares TYPE BIGINT USING shares::BIGINT;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'monitor_stocks'
          AND column_name = 'enabled'
          AND data_type <> 'boolean'
    ) THEN
        ALTER TABLE monitor_stocks ALTER COLUMN enabled DROP DEFAULT;
        ALTER TABLE monitor_stocks ALTER COLUMN enabled TYPE BOOLEAN USING (enabled <> 0);
    END IF;
END $$;

ALTER TABLE monitor_stocks
    ALTER COLUMN reasonable_pe_min TYPE NUMERIC(10, 4) USING reasonable_pe_min::NUMERIC(10, 4),
    ALTER COLUMN reasonable_pe_max TYPE NUMERIC(10, 4) USING reasonable_pe_max::NUMERIC(10, 4),
    ALTER COLUMN enabled SET DEFAULT TRUE,
    ALTER COLUMN enabled SET NOT NULL;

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

-- 4. 重命名语义不准确的列
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'monitor_data_cache' AND column_name = 'created_at'
    ) AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'monitor_data_cache' AND column_name = 'refreshed_at'
    ) THEN
        ALTER TABLE monitor_data_cache RENAME COLUMN created_at TO refreshed_at;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'analysis_reports' AND column_name = 'period'
    ) THEN
        ALTER TABLE analysis_reports RENAME COLUMN period TO report_type;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'analysis_reports' AND column_name = 'kline_count'
    ) THEN
        ALTER TABLE analysis_reports RENAME COLUMN kline_count TO financial_period_count;
    END IF;
END $$;

ALTER TABLE analysis_reports
    ALTER COLUMN code TYPE TEXT,
    ALTER COLUMN stock_name TYPE TEXT,
    ALTER COLUMN report_type TYPE TEXT,
    ALTER COLUMN model_name TYPE TEXT;

ALTER TABLE trade_recaps
    ALTER COLUMN stock_name TYPE TEXT,
    ALTER COLUMN stock_code TYPE TEXT,
    ALTER COLUMN strategy_tag TYPE TEXT;

ALTER TABLE kline_update_log ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP;

-- 5. 统一股票代码格式：裸 6 位按交易所规则补齐 sh/sz/bj 前缀
UPDATE stock_list SET code = lower(btrim(code)) WHERE code <> lower(btrim(code));
UPDATE stock_list
SET code = CASE
    WHEN left(code, 1) IN ('6', '5') THEN 'sh' || code
    WHEN left(code, 1) IN ('0', '3', '1', '2') THEN 'sz' || code
    WHEN left(code, 1) IN ('4', '8') OR left(code, 2) = '92' THEN 'bj' || code
    WHEN left(code, 1) = '9' THEN 'sh' || code
    ELSE 'sz' || code
END
WHERE code ~ '^[0-9]{6}$';

UPDATE portfolio SET code = lower(btrim(code)) WHERE code <> lower(btrim(code));
UPDATE portfolio
SET code = CASE
    WHEN left(code, 1) IN ('6', '5') THEN 'sh' || code
    WHEN left(code, 1) IN ('0', '3', '1', '2') THEN 'sz' || code
    WHEN left(code, 1) IN ('4', '8') OR left(code, 2) = '92' THEN 'bj' || code
    WHEN left(code, 1) = '9' THEN 'sh' || code
    ELSE 'sz' || code
END
WHERE code ~ '^[0-9]{6}$';

UPDATE monitor_stocks SET code = lower(btrim(code)) WHERE code <> lower(btrim(code));
UPDATE monitor_stocks
SET code = CASE
    WHEN left(code, 1) IN ('6', '5') THEN 'sh' || code
    WHEN left(code, 1) IN ('0', '3', '1', '2') THEN 'sz' || code
    WHEN left(code, 1) IN ('4', '8') OR left(code, 2) = '92' THEN 'bj' || code
    WHEN left(code, 1) = '9' THEN 'sh' || code
    ELSE 'sz' || code
END
WHERE code ~ '^[0-9]{6}$';

UPDATE monitor_data_cache SET code = lower(btrim(code)) WHERE code <> lower(btrim(code));
UPDATE monitor_data_cache
SET code = CASE
    WHEN left(code, 1) IN ('6', '5') THEN 'sh' || code
    WHEN left(code, 1) IN ('0', '3', '1', '2') THEN 'sz' || code
    WHEN left(code, 1) IN ('4', '8') OR left(code, 2) = '92' THEN 'bj' || code
    WHEN left(code, 1) = '9' THEN 'sh' || code
    ELSE 'sz' || code
END
WHERE code ~ '^[0-9]{6}$';

UPDATE stock_kline_data SET code = lower(btrim(code)) WHERE code <> lower(btrim(code));
UPDATE stock_kline_data
SET code = CASE
    WHEN left(code, 1) IN ('6', '5') THEN 'sh' || code
    WHEN left(code, 1) IN ('0', '3', '1', '2') THEN 'sz' || code
    WHEN left(code, 1) IN ('4', '8') OR left(code, 2) = '92' THEN 'bj' || code
    WHEN left(code, 1) = '9' THEN 'sh' || code
    ELSE 'sz' || code
END
WHERE code ~ '^[0-9]{6}$';

UPDATE eps_cache SET code = lower(btrim(code)) WHERE code <> lower(btrim(code));
UPDATE eps_cache
SET code = CASE
    WHEN left(code, 1) IN ('6', '5') THEN 'sh' || code
    WHEN left(code, 1) IN ('0', '3', '1', '2') THEN 'sz' || code
    WHEN left(code, 1) IN ('4', '8') OR left(code, 2) = '92' THEN 'bj' || code
    WHEN left(code, 1) = '9' THEN 'sh' || code
    ELSE 'sz' || code
END
WHERE code ~ '^[0-9]{6}$';

UPDATE analysis_reports SET code = lower(btrim(code)) WHERE code <> lower(btrim(code));
UPDATE analysis_reports
SET code = CASE
    WHEN left(code, 1) IN ('6', '5') THEN 'sh' || code
    WHEN left(code, 1) IN ('0', '3', '1', '2') THEN 'sz' || code
    WHEN left(code, 1) IN ('4', '8') OR left(code, 2) = '92' THEN 'bj' || code
    WHEN left(code, 1) = '9' THEN 'sh' || code
    ELSE 'sz' || code
END
WHERE code ~ '^[0-9]{6}$';

UPDATE trade_recaps SET stock_code = lower(btrim(stock_code))
WHERE stock_code IS NOT NULL AND stock_code <> lower(btrim(stock_code));
UPDATE trade_recaps
SET stock_code = CASE
    WHEN left(stock_code, 1) IN ('6', '5') THEN 'sh' || stock_code
    WHEN left(stock_code, 1) IN ('0', '3', '1', '2') THEN 'sz' || stock_code
    WHEN left(stock_code, 1) IN ('4', '8') OR left(stock_code, 2) = '92' THEN 'bj' || stock_code
    WHEN left(stock_code, 1) = '9' THEN 'sh' || stock_code
    ELSE 'sz' || stock_code
END
WHERE stock_code ~ '^[0-9]{6}$';

-- 6. 补齐时间戳缺省值与非空约束
UPDATE stock_list SET created_at = COALESCE(created_at, CURRENT_TIMESTAMP),
    updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)
WHERE created_at IS NULL OR updated_at IS NULL;
UPDATE portfolio SET created_at = COALESCE(created_at, CURRENT_TIMESTAMP),
    updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)
WHERE created_at IS NULL OR updated_at IS NULL;
UPDATE monitor_stocks SET created_at = COALESCE(created_at, CURRENT_TIMESTAMP),
    updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)
WHERE created_at IS NULL OR updated_at IS NULL;
UPDATE monitor_data_cache SET refreshed_at = COALESCE(refreshed_at, CURRENT_TIMESTAMP)
WHERE refreshed_at IS NULL;
UPDATE stock_kline_data SET created_at = COALESCE(created_at, CURRENT_TIMESTAMP),
    updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)
WHERE created_at IS NULL OR updated_at IS NULL;
UPDATE kline_update_log SET created_at = COALESCE(created_at, CURRENT_TIMESTAMP),
    updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)
WHERE created_at IS NULL OR updated_at IS NULL;
UPDATE eps_cache SET created_at = COALESCE(created_at, CURRENT_TIMESTAMP),
    updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)
WHERE created_at IS NULL OR updated_at IS NULL;
UPDATE analysis_reports SET created_at = COALESCE(created_at, CURRENT_TIMESTAMP)
WHERE created_at IS NULL;
UPDATE trade_recaps SET created_at = COALESCE(created_at, CURRENT_TIMESTAMP),
    updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)
WHERE created_at IS NULL OR updated_at IS NULL;

ALTER TABLE stock_list
    ALTER COLUMN created_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN created_at SET NOT NULL,
    ALTER COLUMN updated_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN updated_at SET NOT NULL;
ALTER TABLE portfolio
    ALTER COLUMN created_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN created_at SET NOT NULL,
    ALTER COLUMN updated_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN updated_at SET NOT NULL;
ALTER TABLE monitor_stocks
    ALTER COLUMN reasonable_pe_min SET DEFAULT 15, ALTER COLUMN reasonable_pe_min SET NOT NULL,
    ALTER COLUMN reasonable_pe_max SET DEFAULT 20, ALTER COLUMN reasonable_pe_max SET NOT NULL,
    ALTER COLUMN created_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN created_at SET NOT NULL,
    ALTER COLUMN updated_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN updated_at SET NOT NULL;
ALTER TABLE monitor_data_cache
    ALTER COLUMN refreshed_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN refreshed_at SET NOT NULL;
ALTER TABLE stock_kline_data
    ALTER COLUMN created_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN created_at SET NOT NULL,
    ALTER COLUMN updated_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN updated_at SET NOT NULL;
ALTER TABLE kline_update_log
    ALTER COLUMN created_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN created_at SET NOT NULL,
    ALTER COLUMN updated_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN updated_at SET NOT NULL;
ALTER TABLE eps_cache
    ALTER COLUMN created_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN created_at SET NOT NULL,
    ALTER COLUMN updated_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN updated_at SET NOT NULL;
ALTER TABLE analysis_reports
    ALTER COLUMN created_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN created_at SET NOT NULL;
ALTER TABLE trade_recaps
    ALTER COLUMN created_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN created_at SET NOT NULL,
    ALTER COLUMN updated_at SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN updated_at SET NOT NULL;

-- 7. 重建业务约束
ALTER TABLE stock_list
    DROP CONSTRAINT IF EXISTS stock_list_code_check,
    DROP CONSTRAINT IF EXISTS stock_list_name_check;
ALTER TABLE stock_list
    ADD CONSTRAINT stock_list_code_check CHECK (code ~ '^(sh|sz|bj)[0-9]{6}$'),
    ADD CONSTRAINT stock_list_name_check CHECK (btrim(name) <> '');

ALTER TABLE portfolio
    DROP CONSTRAINT IF EXISTS portfolio_name_check,
    DROP CONSTRAINT IF EXISTS portfolio_cost_price_check,
    DROP CONSTRAINT IF EXISTS portfolio_shares_check;
ALTER TABLE portfolio
    ADD CONSTRAINT portfolio_name_check CHECK (btrim(name) <> ''),
    ADD CONSTRAINT portfolio_cost_price_check CHECK (cost_price > 0),
    ADD CONSTRAINT portfolio_shares_check CHECK (shares > 0 AND shares <= 1000000000000);

ALTER TABLE monitor_stocks
    DROP CONSTRAINT IF EXISTS monitor_stocks_name_check,
    DROP CONSTRAINT IF EXISTS monitor_stocks_timeframe_check,
    DROP CONSTRAINT IF EXISTS monitor_stocks_reasonable_pe_min_check,
    DROP CONSTRAINT IF EXISTS monitor_stocks_reasonable_pe_max_check,
    DROP CONSTRAINT IF EXISTS chk_pe_range;
ALTER TABLE monitor_stocks
    ADD CONSTRAINT monitor_stocks_name_check CHECK (btrim(name) <> ''),
    ADD CONSTRAINT monitor_stocks_timeframe_check CHECK (timeframe IN ('1d', '2d', '3d')),
    ADD CONSTRAINT monitor_stocks_reasonable_pe_min_check CHECK (reasonable_pe_min > 0 AND reasonable_pe_min <= 10000),
    ADD CONSTRAINT monitor_stocks_reasonable_pe_max_check CHECK (reasonable_pe_max > 0 AND reasonable_pe_max <= 10000),
    ADD CONSTRAINT chk_pe_range CHECK (reasonable_pe_max > reasonable_pe_min);

ALTER TABLE monitor_data_cache
    DROP CONSTRAINT IF EXISTS monitor_data_cache_timeframe_check,
    DROP CONSTRAINT IF EXISTS monitor_data_cache_current_price_check;
ALTER TABLE monitor_data_cache
    ADD CONSTRAINT monitor_data_cache_timeframe_check CHECK (timeframe IN ('1d', '2d', '3d')),
    ADD CONSTRAINT monitor_data_cache_current_price_check CHECK (current_price > 0);

ALTER TABLE stock_kline_data
    ADD CONSTRAINT stock_kline_data_open_check CHECK (open > 0),
    ADD CONSTRAINT stock_kline_data_close_check CHECK (close > 0),
    ADD CONSTRAINT stock_kline_data_high_check CHECK (high > 0),
    ADD CONSTRAINT stock_kline_data_low_check CHECK (low > 0),
    ADD CONSTRAINT stock_kline_data_volume_check CHECK (volume >= 0),
    ADD CONSTRAINT stock_kline_data_amount_check CHECK (amount >= 0),
    ADD CONSTRAINT chk_ohlc_valid CHECK (
        high >= open AND high >= close AND high >= low AND low <= open AND low <= close
    );

ALTER TABLE analysis_reports
    DROP CONSTRAINT IF EXISTS analysis_reports_code_check,
    DROP CONSTRAINT IF EXISTS analysis_reports_report_type_check,
    DROP CONSTRAINT IF EXISTS analysis_reports_financial_period_count_check;
ALTER TABLE analysis_reports
    ADD CONSTRAINT analysis_reports_code_check CHECK (code ~ '^(sh|sz|bj)[0-9]{6}$'),
    ADD CONSTRAINT analysis_reports_report_type_check CHECK (btrim(report_type) <> ''),
    ADD CONSTRAINT analysis_reports_financial_period_count_check CHECK (financial_period_count > 0);

ALTER TABLE trade_recaps
    DROP CONSTRAINT IF EXISTS trade_recaps_stock_name_check;
ALTER TABLE trade_recaps
    ADD CONSTRAINT trade_recaps_stock_name_check CHECK (btrim(stock_name) <> '');

-- 8. 补齐外键引用完整性
ALTER TABLE portfolio DROP CONSTRAINT IF EXISTS portfolio_code_fkey;
ALTER TABLE portfolio
    ADD CONSTRAINT portfolio_code_fkey FOREIGN KEY (code)
    REFERENCES stock_list(code) ON UPDATE CASCADE ON DELETE RESTRICT;

ALTER TABLE monitor_stocks DROP CONSTRAINT IF EXISTS monitor_stocks_code_fkey;
ALTER TABLE monitor_stocks
    ADD CONSTRAINT monitor_stocks_code_fkey FOREIGN KEY (code)
    REFERENCES stock_list(code) ON UPDATE CASCADE ON DELETE RESTRICT;

ALTER TABLE monitor_data_cache DROP CONSTRAINT IF EXISTS monitor_data_cache_code_fkey;
ALTER TABLE monitor_data_cache
    ADD CONSTRAINT monitor_data_cache_code_fkey FOREIGN KEY (code)
    REFERENCES monitor_stocks(code) ON UPDATE CASCADE ON DELETE CASCADE;

ALTER TABLE stock_kline_data DROP CONSTRAINT IF EXISTS stock_kline_data_code_fkey;
ALTER TABLE stock_kline_data
    ADD CONSTRAINT stock_kline_data_code_fkey FOREIGN KEY (code)
    REFERENCES stock_list(code) ON UPDATE CASCADE ON DELETE RESTRICT;

ALTER TABLE eps_cache DROP CONSTRAINT IF EXISTS eps_cache_code_fkey;
ALTER TABLE eps_cache
    ADD CONSTRAINT eps_cache_code_fkey FOREIGN KEY (code)
    REFERENCES stock_list(code) ON UPDATE CASCADE ON DELETE CASCADE;

-- 9. 清理重复和低价值索引
DROP INDEX IF EXISTS idx_portfolio_code;
DROP INDEX IF EXISTS idx_portfolio_created;
DROP INDEX IF EXISTS idx_monitor_code;
DROP INDEX IF EXISTS idx_monitor_enabled;
DROP INDEX IF EXISTS idx_monitor_timeframe;
DROP INDEX IF EXISTS idx_monitor_stocks_enabled;
DROP INDEX IF EXISTS idx_monitor_cache_code;
DROP INDEX IF EXISTS idx_monitor_cache_timeframe;
DROP INDEX IF EXISTS idx_monitor_cache_created;
DROP INDEX IF EXISTS idx_monitor_cache_unique;
DROP INDEX IF EXISTS idx_kline_code;
DROP INDEX IF EXISTS idx_kline_code_date;
DROP INDEX IF EXISTS idx_kline_created;
DROP INDEX IF EXISTS idx_update_log_date;
DROP INDEX IF EXISTS idx_update_log_status;
DROP INDEX IF EXISTS idx_alerts_created_at;
DROP INDEX IF EXISTS idx_alerts_status;
DROP INDEX IF EXISTS idx_alerts_type;
DROP INDEX IF EXISTS idx_stock_list_name;
DROP INDEX IF EXISTS idx_stock_list_updated;

CREATE INDEX IF NOT EXISTS idx_monitor_data_cache_refreshed_at ON monitor_data_cache(refreshed_at);

-- 10. 统一 updated_at 触发器
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_set_updated_at ON stock_list;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON stock_list
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON portfolio;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON portfolio
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON monitor_stocks;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON monitor_stocks
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON stock_kline_data;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON stock_kline_data
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON kline_update_log;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON kline_update_log
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON eps_cache;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON eps_cache
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON trade_recaps;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON trade_recaps
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- 11. 记录迁移版本
CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

INSERT INTO schema_migrations (version, description)
VALUES ('002_schema_refactor', '统一数值与日期类型、规范化股票代码、补齐约束与外键、清理遗留对象')
ON CONFLICT (version) DO NOTHING;

COMMIT;
