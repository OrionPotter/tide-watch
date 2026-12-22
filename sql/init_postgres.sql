-- Tidewatch PostgreSQL 数据库初始化脚本（新数据库）
-- 已有旧版数据库请勿直接使用本脚本升级，请执行 sql/migrations/002_schema_refactor.sql

CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- 股票代码主表（沪深京 A 股，统一使用 sh/sz/bj + 6 位数字）
CREATE TABLE IF NOT EXISTS stock_list (
    code TEXT PRIMARY KEY CHECK (code ~ '^(sh|sz|bj)[0-9]{6}$'),
    name TEXT NOT NULL CHECK (btrim(name) <> ''),
    last_update TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 持仓表
CREATE TABLE IF NOT EXISTS portfolio (
    id SERIAL PRIMARY KEY,
    code TEXT NOT NULL UNIQUE
        REFERENCES stock_list(code) ON UPDATE CASCADE ON DELETE RESTRICT,
    name TEXT NOT NULL CHECK (btrim(name) <> ''),
    cost_price NUMERIC(18, 4) NOT NULL CHECK (cost_price > 0),
    shares BIGINT NOT NULL CHECK (shares > 0 AND shares <= 1000000000000),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 监控股票表
CREATE TABLE IF NOT EXISTS monitor_stocks (
    id SERIAL PRIMARY KEY,
    code TEXT NOT NULL UNIQUE
        REFERENCES stock_list(code) ON UPDATE CASCADE ON DELETE RESTRICT,
    name TEXT NOT NULL CHECK (btrim(name) <> ''),
    timeframe TEXT NOT NULL CHECK (timeframe IN ('1d', '2d', '3d')),
    reasonable_pe_min NUMERIC(10, 4) NOT NULL DEFAULT 15
        CONSTRAINT monitor_stocks_reasonable_pe_min_check CHECK (reasonable_pe_min > 0 AND reasonable_pe_min <= 10000),
    reasonable_pe_max NUMERIC(10, 4) NOT NULL DEFAULT 20
        CONSTRAINT monitor_stocks_reasonable_pe_max_check CHECK (reasonable_pe_max > 0 AND reasonable_pe_max <= 10000),
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_pe_range CHECK (reasonable_pe_max > reasonable_pe_min)
);

-- 监控数据缓存表（每只监控股票每个周期一行，refreshed_at 为最近刷新时间）
CREATE TABLE IF NOT EXISTS monitor_data_cache (
    id SERIAL PRIMARY KEY,
    code TEXT NOT NULL
        REFERENCES monitor_stocks(code) ON UPDATE CASCADE ON DELETE CASCADE,
    timeframe TEXT NOT NULL CHECK (timeframe IN ('1d', '2d', '3d')),
    current_price NUMERIC(18, 6) NOT NULL CHECK (current_price > 0),
    ema144 NUMERIC(18, 6),
    ema188 NUMERIC(18, 6),
    ema5 NUMERIC(18, 6),
    ema10 NUMERIC(18, 6),
    ema20 NUMERIC(18, 6),
    ema30 NUMERIC(18, 6),
    ema60 NUMERIC(18, 6),
    ema7 NUMERIC(18, 6),
    ema21 NUMERIC(18, 6),
    ema42 NUMERIC(18, 6),
    eps_forecast NUMERIC(18, 6),
    refreshed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (code, timeframe)
);

-- 日线 K 线数据表
CREATE TABLE IF NOT EXISTS stock_kline_data (
    id SERIAL PRIMARY KEY,
    code TEXT NOT NULL
        REFERENCES stock_list(code) ON UPDATE CASCADE ON DELETE RESTRICT,
    date DATE NOT NULL,
    open NUMERIC(18, 4) NOT NULL CHECK (open > 0),
    close NUMERIC(18, 4) NOT NULL CHECK (close > 0),
    high NUMERIC(18, 4) NOT NULL CHECK (high > 0),
    low NUMERIC(18, 4) NOT NULL CHECK (low > 0),
    volume BIGINT NOT NULL CHECK (volume >= 0),
    amount NUMERIC(20, 4) NOT NULL CHECK (amount >= 0),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (code, date),
    CONSTRAINT chk_ohlc_valid CHECK (
        high >= open AND high >= close AND high >= low AND low <= open AND low <= close
    )
);

-- 每日 K 线更新日志表
CREATE TABLE IF NOT EXISTS kline_update_log (
    id SERIAL PRIMARY KEY,
    update_date DATE UNIQUE NOT NULL,
    success_count INTEGER NOT NULL DEFAULT 0 CHECK (success_count >= 0),
    total_count INTEGER NOT NULL DEFAULT 0 CHECK (total_count >= 0),
    status TEXT NOT NULL CHECK (status IN ('success', 'partial', 'failed')),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_count_valid CHECK (success_count <= total_count)
);

-- EPS 预测缓存表
CREATE TABLE IF NOT EXISTS eps_cache (
    code TEXT PRIMARY KEY
        REFERENCES stock_list(code) ON UPDATE CASCADE ON DELETE CASCADE,
    eps_value NUMERIC(18, 6),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 基本面分析报告表
CREATE TABLE IF NOT EXISTS analysis_reports (
    id SERIAL PRIMARY KEY,
    code TEXT NOT NULL CONSTRAINT analysis_reports_code_check
        CHECK (code ~ '^(sh|sz|bj)[0-9]{6}$'),
    stock_name TEXT,
    report_type TEXT NOT NULL CONSTRAINT analysis_reports_report_type_check
        CHECK (btrim(report_type) <> ''),
    financial_period_count INTEGER NOT NULL CONSTRAINT analysis_reports_financial_period_count_check
        CHECK (financial_period_count > 0),
    model_name TEXT NOT NULL,
    prompt_text TEXT NOT NULL,
    input_payload JSONB NOT NULL,
    analysis_markdown TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 交易复盘表
CREATE TABLE IF NOT EXISTS trade_recaps (
    id SERIAL PRIMARY KEY,
    review_date TIMESTAMP NOT NULL,
    stock_name TEXT NOT NULL CONSTRAINT trade_recaps_stock_name_check CHECK (btrim(stock_name) <> ''),
    stock_code TEXT,
    take_profit NUMERIC(12, 4),
    stop_loss NUMERIC(12, 4),
    risk_reward_ratio NUMERIC(12, 4),
    profit_amount NUMERIC(14, 2),
    is_success BOOLEAN NOT NULL DEFAULT FALSE,
    failure_reason TEXT,
    strategy_tag TEXT,
    summary TEXT,
    lessons_learned TEXT,
    notes TEXT,
    image_path TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 迁移记录表
CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 仅保留查询实际需要且不与唯一约束重复的索引
CREATE INDEX IF NOT EXISTS idx_stock_list_last_update ON stock_list(last_update);
CREATE INDEX IF NOT EXISTS idx_monitor_data_cache_refreshed_at ON monitor_data_cache(refreshed_at);
CREATE INDEX IF NOT EXISTS idx_kline_date ON stock_kline_data(date);
CREATE INDEX IF NOT EXISTS idx_eps_cache_updated_at ON eps_cache(updated_at);
CREATE INDEX IF NOT EXISTS idx_analysis_reports_created_at ON analysis_reports(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_analysis_reports_code ON analysis_reports(code);
CREATE INDEX IF NOT EXISTS idx_trade_recaps_review_date ON trade_recaps(review_date DESC);
CREATE INDEX IF NOT EXISTS idx_trade_recaps_stock_code ON trade_recaps(stock_code);

-- updated_at 统一由触发器维护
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

-- 示例数据：先写入代码主表，满足外键约束
INSERT INTO stock_list (code, name) VALUES
('sh600036', '招商银行'),
('sh600096', '云天化'),
('sh600177', '雅戈尔'),
('sh600282', '南钢股份'),
('sh600350', '山东高速'),
('sh600690', '海尔智家'),
('sh600886', '国投电力'),
('sh600900', '长江电力'),
('sh600938', '中国海油'),
('sh601006', '大秦铁路'),
('sh601088', '中国神华'),
('sh601169', '北京银行'),
('sh601225', '陕西煤业'),
('sh601899', '紫金矿业'),
('sh601919', '中远海控'),
('sh603565', '中谷物流'),
('sz000895', '双汇发展'),
('sz000915', '华特达因'),
('sz002142', '宁波银行')
ON CONFLICT (code) DO NOTHING;

INSERT INTO portfolio (code, name, cost_price, shares) VALUES
('sh600900', '长江电力', 27.69, 2000),
('sz000895', '双汇发展', 4.95, 100),
('sh601169', '北京银行', 5.66, 100),
('sh601919', '中远海控', 11.99, 5800),
('sh600886', '国投电力', 14.55, 1400)
ON CONFLICT (code) DO NOTHING;

INSERT INTO monitor_stocks (code, name, timeframe, reasonable_pe_min, reasonable_pe_max) VALUES
('sh600036', '招商银行', '2d', 6.5, 9.0),
('sh600096', '云天化', '1d', 8.0, 12.0),
('sh600177', '雅戈尔', '2d', 8.0, 12.0),
('sh600282', '南钢股份', '2d', 11.5, 16.0),
('sh600350', '山东高速', '3d', 12.0, 18.0),
('sh600690', '海尔智家', '2d', 11.0, 16.0),
('sh600886', '国投电力', '3d', 15.0, 22.0),
('sh600900', '长江电力', '1d', 20.0, 25.0),
('sh600938', '中国海油', '2d', 9.0, 14.0),
('sh601006', '大秦铁路', '3d', 11.0, 16.0),
('sh601088', '中国神华', '1d', 12.5, 18.0),
('sh601169', '北京银行', '2d', 4.5, 7.0),
('sh601225', '陕西煤业', '1d', 10.0, 15.0),
('sh601899', '紫金矿业', '2d', 14.0, 20.0),
('sh601919', '中远海控', '1d', 7.0, 12.0),
('sh603565', '中谷物流', '2d', 9.0, 14.0),
('sz000895', '双汇发展', '1d', 16.5, 22.0),
('sz000915', '华特达因', '2d', 15.0, 20.0),
('sz002142', '宁波银行', '2d', 6.0, 9.0)
ON CONFLICT (code) DO NOTHING;

INSERT INTO schema_migrations (version, description)
VALUES ('002_schema_refactor', '统一数值与日期类型、规范化股票代码、补齐约束与外键、清理遗留对象')
ON CONFLICT (version) DO NOTHING;
