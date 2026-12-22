import asyncio
import logging
import threading
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal
from logging.handlers import RotatingFileHandler
from pathlib import Path
from unittest.mock import AsyncMock

import pandas as pd
import pytest

from repositories import cache_repository, eps_cache_repository, kline_repository, stock_list_repository
from repositories.cache_repository import MonitorDataCacheRepository
from repositories.eps_cache_repository import EpsCacheRepository
from repositories.kline_repository import KlineRepository
from repositories.stock_list_repository import StockListRepository
from services import dividends, eps_service, portfolio_service
from services.portfolio_service import PortfolioService
from utils import db
from utils.db import DatabaseUnavailableError


def _ctx(conn):
    @asynccontextmanager
    async def factory():
        yield conn

    return factory()


def test_eps_sync_failure_marks_backoff(monkeypatch):
    calls = []

    def failing_forecast(**kwargs):
        calls.append(kwargs)
        raise RuntimeError('eps down')

    monkeypatch.setattr(eps_service.ak, 'stock_profit_forecast_ths', failing_forecast)
    assert eps_service.get_current_year_eps_forecast('600900') is None
    assert eps_service.get_current_year_eps_forecast('600900') is None
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_eps_async_timeout_marks_backoff(monkeypatch):
    calls = []
    release = threading.Event()

    def slow_fetch(code):
        calls.append(code)
        release.wait(1)
        return None

    monkeypatch.setattr(eps_service, '_fetch_eps_forecast', slow_fetch)
    monkeypatch.setenv('EPS_TIMEOUT_SECONDS', '0.05')
    try:
        assert await eps_service.get_current_year_eps_forecast_async('600900') is None
        assert await eps_service.get_current_year_eps_forecast_async('600900') is None
        assert len(calls) == 1
    finally:
        release.set()


@pytest.mark.asyncio
async def test_eps_async_success_and_backoff_reset(monkeypatch):
    monkeypatch.setattr(eps_service, '_fetch_eps_forecast', lambda code: 1.25)
    assert await eps_service.get_current_year_eps_forecast_async('600900') == 1.25
    assert eps_service._is_in_backoff('600900') is False
    eps_service._mark_failure('600900')
    assert await eps_service.get_current_year_eps_forecast_async('600900') is None
    eps_service.clear_eps_cache()
    assert await eps_service.get_current_year_eps_forecast_async('600900') == 1.25


def test_dividend_failure_marks_backoff(monkeypatch):
    calls = []

    def failing_lookup(*args):
        calls.append(args)
        raise RuntimeError('network down')

    monkeypatch.setattr(dividends, '_lookup', failing_lookup)
    assert dividends.dividend_ttm('sh600900') is None
    assert dividends.dividend_ttm('600900') is None
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_quote_failure_backoff_and_force_refresh(monkeypatch):
    state = {'calls': 0, 'fail': True}

    async def fake_provider(code):
        state['calls'] += 1
        if state['fail']:
            return code, None, None, None
        return code, 10.5, None, None

    monkeypatch.setattr(PortfolioService, '_fetch_stock_price_from_providers', fake_provider)
    assert await PortfolioService._fetch_stock_price('sh600900') == ('sh600900', None, None, None)
    assert await PortfolioService._fetch_stock_price('sh600900') == ('sh600900', None, None, None)
    assert state['calls'] == 1

    state['fail'] = False
    assert (await PortfolioService._fetch_stock_price('sh600900', ignore_backoff=True))[1] == 10.5
    assert 'sh600900' not in PortfolioService._quote_failure_cache
    assert (await PortfolioService._fetch_stock_price('sh600900'))[1] == 10.5
    assert state['calls'] == 3


@pytest.mark.asyncio
async def test_quote_total_timeout_sets_backoff(monkeypatch):
    calls = []

    async def slow_provider(code):
        calls.append(code)
        await asyncio.sleep(1)
        return code, 10.0, None, None

    monkeypatch.setattr(PortfolioService, '_fetch_stock_price_from_providers', slow_provider)
    monkeypatch.setenv('QUOTE_TOTAL_TIMEOUT_SECONDS', '0.02')
    assert await PortfolioService._fetch_stock_price('sh600900') == ('sh600900', None, None, None)
    assert await PortfolioService._fetch_stock_price('sh600900') == ('sh600900', None, None, None)
    assert len(calls) == 1


def test_parse_tencent_batch_prices_skips_invalid_lines():
    text = (
        'v_sh600900="1~长江电力~600900~30.54~30.07~30.03~";\n'
        'v_sz000001="51~平安银行~000001~0~10.00~";\n'
        'v_bad="1~无效~000000~10.00~";\n'
        '<html></html>'
    )
    assert PortfolioService._parse_tencent_batch_prices(text) == {'sh600900': 30.54}


@pytest.mark.asyncio
async def test_batch_prices_uses_batch_cache_and_single_fallback(monkeypatch):
    monkeypatch.setattr(PortfolioService, '_quote_batch_cache', {})
    batch = AsyncMock(return_value={'sh600900': 30.5})
    single = AsyncMock(return_value=('sz000001', 9.8, None, None))
    monkeypatch.setattr(PortfolioService, '_fetch_tencent_batch_prices', batch)
    monkeypatch.setattr(PortfolioService, '_fetch_stock_price', single)

    prices = await PortfolioService.get_batch_prices(['sh600900', '000001'], force_refresh=True)

    assert prices == {'sh600900': 30.5, '000001': 9.8}
    batch.assert_awaited_once_with(['sh600900', 'sz000001'])
    single.assert_awaited_once_with('sz000001', ignore_backoff=True)

    cached = await PortfolioService.get_batch_prices(['sh600900', 'sz000001'])
    assert cached == {'sh600900': 30.5, 'sz000001': 9.8}
    assert batch.await_count == 1
    assert single.await_count == 1


@pytest.mark.asyncio
async def test_spot_snapshot_failure_marks_backoff(monkeypatch):
    calls = []

    def failing_spot():
        calls.append(1)
        raise RuntimeError('spot down')

    monkeypatch.setattr(portfolio_service.ak, 'stock_zh_a_spot_em', failing_spot)
    assert await PortfolioService._get_spot_snapshot() == {}
    assert await PortfolioService._get_spot_snapshot() == {}
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_spot_snapshot_skips_invalid_rows_and_caches_success(monkeypatch):
    frame = pd.DataFrame([
        {'代码': '600900', '最新价': 28.5, '股息率-动态': 3.2},
        {'代码': '000001', '最新价': float('nan'), '股息率-动态': 1.0},
        {'代码': '000002', '最新价': 0, '股息率-动态': 1.0},
    ])
    calls = []

    def fake_spot():
        calls.append(1)
        return frame

    monkeypatch.setattr(portfolio_service.ak, 'stock_zh_a_spot_em', fake_spot)
    snapshot = await PortfolioService._get_spot_snapshot()
    assert list(snapshot) == ['600900']
    price, dividend, rate = snapshot['600900']
    assert price == 28.5
    assert rate == 3.2
    assert dividend == pytest.approx(28.5 * 3.2 / 100)
    assert await PortfolioService._get_spot_snapshot() == snapshot
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_get_db_conn_translates_pool_errors(monkeypatch):
    class BrokenPool:
        async def acquire(self):
            raise ConnectionRefusedError('down')

    async def fake_get_pool():
        return BrokenPool()

    monkeypatch.setattr(db, 'get_pool', fake_get_pool)
    with pytest.raises(DatabaseUnavailableError):
        async with db.get_db_conn():
            pass


@pytest.mark.asyncio
async def test_get_db_conn_translates_connection_loss(monkeypatch):
    class Pool:
        async def acquire(self):
            return object()

        async def release(self, conn):
            pass

    async def fake_get_pool():
        return Pool()

    monkeypatch.setattr(db, 'get_pool', fake_get_pool)
    with pytest.raises(DatabaseUnavailableError):
        async with db.get_db_conn():
            raise ConnectionResetError('lost')


def test_cache_repository_convert_value():
    assert MonitorDataCacheRepository.convert_value(None) is None
    assert MonitorDataCacheRepository.convert_value(Decimal('1.25')) == 1.25
    assert MonitorDataCacheRepository.convert_value(3) == 3.0
    assert MonitorDataCacheRepository.convert_value('text') == 'text'


@pytest.mark.asyncio
async def test_monitor_cache_batch_query_uses_db_freshness_and_converts_values(monkeypatch):
    conn = AsyncMock()
    now = datetime(2026, 2, 10, 10, 0, 0)
    conn.fetch.return_value = [
        {
            'id': 1,
            'code': 'sh600900',
            'timeframe': '1d',
            'current_price': Decimal('28.123456'),
            'ema144': Decimal('27.5'),
            'ema188': Decimal('27.0'),
            'ema5': None,
            'ema10': None,
            'ema20': None,
            'ema30': None,
            'ema60': None,
            'ema7': None,
            'ema21': None,
            'ema42': None,
            'eps_forecast': Decimal('1.35'),
            'refreshed_at': now,
        },
        {
            'id': 2,
            'code': 'sh600900',
            'timeframe': '1d',
            'current_price': Decimal('99.0'),
            'ema144': None,
            'ema188': None,
            'ema5': None,
            'ema10': None,
            'ema20': None,
            'ema30': None,
            'ema60': None,
            'ema7': None,
            'ema21': None,
            'ema42': None,
            'eps_forecast': None,
            'refreshed_at': now,
        },
    ]
    monkeypatch.setattr(cache_repository, 'get_db_conn', lambda: _ctx(conn))
    result = await MonitorDataCacheRepository.get_batch_by_code_and_timeframe(
        [('sh600900', '1d'), ('sh600900', '1d')],
        30,
    )
    cached = result[('sh600900', '1d')]
    assert cached.id == 1
    assert cached.current_price == 28.123456
    assert cached.ema144 == 27.5
    assert cached.eps_forecast == 1.35

    sql, codes, timeframes, max_age = conn.fetch.await_args.args
    assert 'CURRENT_TIMESTAMP' in sql
    assert 'refreshed_at' in sql
    assert 'UNNEST' in sql
    assert codes == ['sh600900']
    assert timeframes == ['1d']
    assert max_age == 30


@pytest.mark.asyncio
async def test_monitor_cache_query_without_age_filter(monkeypatch):
    conn = AsyncMock()
    conn.fetch.return_value = []
    monkeypatch.setattr(cache_repository, 'get_db_conn', lambda: _ctx(conn))
    await MonitorDataCacheRepository.get_batch_by_code_and_timeframe([('sh600900', '1d')], None)
    sql, codes, timeframes = conn.fetch.await_args.args
    assert 'CURRENT_TIMESTAMP' not in sql
    assert 'UNNEST' in sql
    assert codes == ['sh600900']
    assert timeframes == ['1d']


@pytest.mark.asyncio
async def test_eps_cache_get_filters_in_sql_and_converts_decimal(monkeypatch):
    conn = AsyncMock()
    conn.fetchrow.return_value = {'eps_value': Decimal('1.23')}
    monkeypatch.setattr(eps_cache_repository, 'get_db_conn', lambda: _ctx(conn))
    assert await EpsCacheRepository.get('sh600900') == 1.23
    sql, code = conn.fetchrow.await_args.args
    assert 'CURRENT_TIMESTAMP' in sql and '24 hours' in sql
    assert code == 'sh600900'


@pytest.mark.asyncio
async def test_eps_cache_set_reraises_database_error(monkeypatch):
    conn = AsyncMock()
    conn.execute.side_effect = DatabaseUnavailableError('down')
    monkeypatch.setattr(eps_cache_repository, 'get_db_conn', lambda: _ctx(conn))
    with pytest.raises(DatabaseUnavailableError):
        await EpsCacheRepository.set('sh600900', 1.23)


def test_kline_repository_helpers():
    assert kline_repository._to_date('2026-02-10') == date(2026, 2, 10)
    assert kline_repository._to_date(datetime(2026, 2, 10, 15, 0)) == date(2026, 2, 10)
    assert kline_repository._format_date(date(2026, 2, 10)) == '2026-02-10'
    assert kline_repository._format_date('2026-02-10T00:00:00') == '2026-02-10'
    assert kline_repository._to_float(float('nan'), 1.5) == 1.5
    assert kline_repository._to_float(float('inf'), 2.0) == 2.0
    assert kline_repository._to_float(Decimal('3.5')) == 3.5
    assert kline_repository._to_int('12.9') == 12

    frame = kline_repository._build_rows([
        {'date': date(2026, 2, 10), 'open': Decimal('10.5'), 'close': 10.8, 'high': 11,
         'low': 10, 'volume': 100, 'amount': Decimal('1080.0')},
        {'date': date(2026, 2, 9), 'open': 10.2, 'close': 10.3, 'high': 10.6,
         'low': 10.1, 'volume': 90, 'amount': 930.0},
    ])
    assert list(frame.columns) == ['日期', '开盘', '收盘', '最高', '最低', 'volume', 'amount']
    assert list(frame['日期']) == ['2026-02-09', '2026-02-10']
    assert frame.iloc[0]['开盘'] == 10.2


@pytest.mark.asyncio
async def test_kline_save_batch_passes_date_objects(monkeypatch):
    conn = AsyncMock()
    monkeypatch.setattr(kline_repository, 'get_db_conn', lambda: _ctx(conn))
    frame = pd.DataFrame({
        '日期': ['2026-02-10'],
        '开盘': [10.5],
        '收盘': [10.8],
        '最高': [11.0],
        '最低': [10.3],
        'volume': [1000000],
        'amount': [10800000],
    })
    assert await KlineRepository.save_batch('sh600900', frame) == (True, 1)
    rows = conn.executemany.await_args.args[1]
    assert rows == [(
        'sh600900',
        date(2026, 2, 10),
        10.5,
        10.8,
        11.0,
        10.3,
        1000000,
        10800000.0,
    )]


@pytest.mark.asyncio
async def test_kline_save_batch_reraises_database_error(monkeypatch):
    conn = AsyncMock()
    conn.executemany.side_effect = DatabaseUnavailableError('down')
    monkeypatch.setattr(kline_repository, 'get_db_conn', lambda: _ctx(conn))
    frame = pd.DataFrame({
        '日期': ['2026-02-10'],
        '开盘': [10.5],
        '收盘': [10.8],
        '最高': [11.0],
        '最低': [10.3],
        'volume': [1000],
        'amount': [10800],
    })
    with pytest.raises(DatabaseUnavailableError):
        await KlineRepository.save_batch('sh600900', frame)


@pytest.mark.asyncio
async def test_stock_list_repository_pagination_and_search_escaping(monkeypatch):
    conn = AsyncMock()
    conn.fetch.return_value = []
    monkeypatch.setattr(stock_list_repository, 'get_db_conn', lambda: _ctx(conn))

    assert await StockListRepository.get_all(limit=200, offset=10) == []
    sql, limit, offset = conn.fetch.await_args.args
    assert 'LIMIT' in sql and 'OFFSET' in sql
    assert (limit, offset) == (200, 10)

    await StockListRepository.search_by_name('50%_\\', limit=20)
    sql, pattern, limit = conn.fetch.await_args.args
    assert 'ESCAPE' in sql
    assert pattern == '%50\\%\\_\\\\%'
    assert limit == 20


@pytest.mark.asyncio
async def test_stock_list_batch_upsert_normalizes_codes_and_skips_invalid(monkeypatch):
    conn = AsyncMock()
    monkeypatch.setattr(stock_list_repository, 'get_db_conn', lambda: _ctx(conn))

    ok, count = await StockListRepository.batch_upsert([
        {'code': ' 600000 ', 'name': ' PF Bank '},
        {'code': '000001', 'name': 'Ping An'},
        {'code': 'sh600000', 'name': 'PF Bank New'},
        {'code': 'bad', 'name': 'Invalid'},
        {'code': 'sh600001', 'name': '   '},
    ])

    assert (ok, count) == (True, 2)
    rows = conn.executemany.await_args.args[1]
    assert rows == [('sh600000', 'PF Bank New'), ('sz000001', 'Ping An')]

    conn.reset_mock()
    assert await StockListRepository.batch_upsert([{'code': 'bad', 'name': 'Invalid'}]) == (False, '没有有效的股票数据')
    conn.executemany.assert_not_awaited()


@pytest.mark.asyncio
async def test_stock_list_get_by_code_queries_variants(monkeypatch):
    conn = AsyncMock()
    conn.fetchrow.return_value = None
    monkeypatch.setattr(stock_list_repository, 'get_db_conn', lambda: _ctx(conn))

    assert await StockListRepository.get_by_code('600000') is None
    _, variants, normalized = conn.fetchrow.await_args.args
    assert variants == ['sh600000', '600000']
    assert normalized == 'sh600000'


def test_monitor_pe_validation_rejects_values_over_limit():
    from repositories.monitor_repository import _validate_monitor_fields

    with pytest.raises(ValueError, match='不超过 10000'):
        _validate_monitor_fields('Test', '1d', 15, 10001)
    with pytest.raises(ValueError, match='不超过 10000'):
        _validate_monitor_fields('Test', None, None, 10001, require_all=False)


def test_logger_builds_utf8_rotating_file_handler(monkeypatch, work_dir):
    from utils.logger import _build_file_handler

    log_path = work_dir / 'logs' / 'app.log'
    monkeypatch.setenv('TIDEWATCH_LOG_FILE', str(log_path))
    handler = _build_file_handler(logging.INFO, logging.Formatter('%(message)s'))
    assert isinstance(handler, RotatingFileHandler)
    try:
        assert Path(handler.baseFilename) == log_path
        assert handler.encoding.lower() == 'utf-8'
        assert log_path.parent.is_dir()
    finally:
        handler.close()


def test_templates_use_local_vendor_assets():
    root = Path(__file__).resolve().parents[1]
    templates = list((root / 'templates').glob('*.html'))
    assert templates
    for path in templates:
        assert 'cdn.bootcdn.net' not in path.read_text(encoding='utf-8')

    assert (root / 'static' / 'vendor' / 'bootstrap.min.css').stat().st_size > 100000
    assert (root / 'static' / 'vendor' / 'marked.min.js').stat().st_size > 10000
    tools_html = (root / 'templates' / 'tools.html').read_text(encoding='utf-8')
    assert '/static/vendor/bootstrap.min.css' in tools_html
    assert '/api/tools/portfolio-stocks' in tools_html
