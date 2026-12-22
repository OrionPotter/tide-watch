import json
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pandas as pd
import pytest

from services.data_service import DataService
from services.fundamental_analysis_service import FundamentalAnalysisService
from services.kline_service import KlineService
from utils.kline_utils import resample_kline
from utils.paths import PROJECT_ROOT
from utils.stock_code import (
    is_valid_stock_code,
    normalize_stock_code,
    stock_code_variants,
    strip_stock_prefix,
    try_normalize_stock_code,
)


def _daily_frame(count):
    dates = pd.date_range('2024-01-01', periods=count, freq='B')
    close = pd.Series([10 + (i % 7) * 0.1 for i in range(count)], dtype=float)
    return pd.DataFrame({
        '日期': dates.strftime('%Y-%m-%d'),
        '开盘': close - 0.05,
        '收盘': close,
        '最高': close + 0.1,
        '最低': close - 0.1,
        'volume': [1000] * count,
        'amount': [10000.0] * count,
    })


def _monitor_result(code, timeframe, eps=None):
    return {
        'code': code,
        'name': code,
        'current_price': 12.0,
        'ema144': 11.0,
        'ema188': 10.0,
        'ema5': None,
        'ema10': None,
        'ema20': None,
        'ema30': None,
        'ema60': None,
        'ema7': None,
        'ema21': None,
        'ema42': None,
        'eps_forecast': eps,
        'timeframe': timeframe,
        'reasonable_pe_min': 15,
        'reasonable_pe_max': 20,
    }


class TestStockCode:
    def test_normalize_canonical_and_bare_codes(self):
        assert normalize_stock_code('600000') == 'sh600000'
        assert normalize_stock_code(' 000001 ') == 'sz000001'
        assert normalize_stock_code('300750') == 'sz300750'
        assert normalize_stock_code('830799') == 'bj830799'
        assert normalize_stock_code('SH600519') == 'sh600519'

    def test_invalid_codes_rejected(self):
        for value in ('', 'abc', 'sh60000', 'sh6000000', '600000.SH', None):
            with pytest.raises(ValueError):
                normalize_stock_code(value)
            assert is_valid_stock_code(value) is False

    def test_variants_and_helpers(self):
        assert stock_code_variants('sh600000') == ['sh600000', '600000']
        assert stock_code_variants('600000') == ['sh600000', '600000']
        assert stock_code_variants('abc') == ['abc']
        assert strip_stock_prefix('SH600519') == '600519'
        assert try_normalize_stock_code('000001') == 'sz000001'
        assert try_normalize_stock_code('ABC') == 'abc'


class TestResampleKline:
    def _frame(self):
        return pd.DataFrame({
            '日期': ['2026-01-05', '2026-01-06', '2026-01-07', '2026-01-08', '2026-01-09'],
            '开盘': [1.0, 2.0, 3.0, 4.0, 5.0],
            '收盘': [2.0, 3.0, 4.0, 5.0, 6.0],
            '最高': [3.0, 4.0, 5.0, 6.0, 7.0],
            '最低': [0.0, 1.0, 2.0, 3.0, 4.0],
            'volume': [10, 20, 30, 40, 50],
            'amount': [100.0, 200.0, 300.0, 400.0, 500.0],
        })

    def test_two_day_bars(self):
        result = resample_kline(self._frame(), '2d')
        assert list(result.columns) == list(self._frame().columns)
        assert len(result) == 3
        assert result.iloc[0].to_dict() == {
            '日期': '2026-01-06', '开盘': 1.0, '收盘': 3.0, '最高': 4.0, '最低': 0.0,
            'volume': 30, 'amount': 300.0,
        }
        assert result.iloc[1]['日期'] == '2026-01-08'
        assert result.iloc[1]['开盘'] == 3.0
        assert result.iloc[1]['收盘'] == 5.0
        assert result.iloc[1]['volume'] == 70
        assert result.iloc[2]['日期'] == '2026-01-09'
        assert result.iloc[2]['volume'] == 50

    def test_three_day_bars(self):
        result = resample_kline(self._frame(), '3d')
        assert len(result) == 2
        assert result.iloc[0]['日期'] == '2026-01-07'
        assert result.iloc[0]['收盘'] == 4.0
        assert result.iloc[0]['volume'] == 60
        assert result.iloc[1]['日期'] == '2026-01-09'
        assert result.iloc[1]['开盘'] == 4.0
        assert result.iloc[1]['收盘'] == 6.0
        assert result.iloc[1]['amount'] == 900.0

    def test_daily_and_empty_unchanged(self):
        frame = self._frame()
        assert resample_kline(frame, '1d') is frame
        assert resample_kline(None, '2d') is None
        empty = pd.DataFrame()
        assert resample_kline(empty, '2d') is empty


class TestMonitorData:
    def test_two_day_monitor_requires_enough_resampled_bars(self):
        stock = SimpleNamespace(code='sh600000', name='Test', timeframe='2d')
        passes = DataService._build_monitor_result_from_market_data(stock, None, _daily_frame(376), 12.0)
        assert passes is not None
        assert passes['timeframe'] == '2d'
        assert passes['ema144'] is not None

        fails = DataService._build_monitor_result_from_market_data(stock, None, _daily_frame(374), 12.0)
        assert fails is None

    def test_three_day_monitor_resamples_before_ema(self):
        stock = SimpleNamespace(code='sh600000', name='Test', timeframe='3d')
        passes = DataService._build_monitor_result_from_market_data(stock, None, _daily_frame(564), 12.0)
        assert passes is not None
        assert passes['timeframe'] == '3d'

        fails = DataService._build_monitor_result_from_market_data(stock, None, _daily_frame(561), 12.0)
        assert fails is None

    @pytest.mark.asyncio
    async def test_cached_monitor_rows_are_not_rewritten(self):
        stock = SimpleNamespace(
            code='sh600000', name='Cached', timeframe='1d',
            reasonable_pe_min=15, reasonable_pe_max=20,
        )
        cached = SimpleNamespace(
            current_price=10.0, ema144=9.0, ema188=8.0,
            ema5=None, ema10=None, ema20=None, ema30=None, ema60=None,
            ema7=None, ema21=None, ema42=None, eps_forecast=1.2,
        )
        with patch(
            'repositories.cache_repository.MonitorDataCacheRepository.clean_old_data',
            new_callable=AsyncMock,
        ) as mock_clean, patch(
            'repositories.cache_repository.MonitorDataCacheRepository.get_batch_by_code_and_timeframe',
            new_callable=AsyncMock,
        ) as mock_batch, patch(
            'repositories.cache_repository.MonitorDataCacheRepository.save_batch',
            new_callable=AsyncMock,
        ) as mock_save, patch(
            'repositories.monitor_repository.MonitorStockRepository.get_enabled',
            new_callable=AsyncMock,
        ) as mock_enabled:
            mock_clean.return_value = 0
            mock_enabled.return_value = [stock]
            mock_batch.return_value = {(stock.code, stock.timeframe): cached}

            results = await DataService.get_monitor_data()

        assert len(results) == 1
        assert results[0]['eps_forecast'] == 1.2
        mock_save.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_refresh_monitor_data_reuses_cached_emas(self):
        stock = SimpleNamespace(
            code='sh600000', name='Cached', timeframe='1d',
            reasonable_pe_min=15, reasonable_pe_max=20,
        )
        cached = SimpleNamespace(
            current_price=10.0, ema144=9.0, ema188=8.0,
            ema5=10.5, ema10=10.6, ema20=10.7, ema30=None, ema60=None,
            ema7=None, ema21=None, ema42=None, eps_forecast=1.2,
        )
        with patch(
            'repositories.cache_repository.MonitorDataCacheRepository.clean_old_data',
            new_callable=AsyncMock,
        ) as mock_clean, patch(
            'repositories.cache_repository.MonitorDataCacheRepository.get_batch_by_code_and_timeframe',
            new_callable=AsyncMock,
        ) as mock_cache_get, patch(
            'repositories.cache_repository.MonitorDataCacheRepository.save_batch',
            new_callable=AsyncMock,
        ) as mock_save, patch(
            'repositories.monitor_repository.MonitorStockRepository.get_enabled',
            new_callable=AsyncMock,
        ) as mock_enabled, patch(
            'repositories.kline_repository.KlineRepository.get_batch_by_codes',
            new_callable=AsyncMock,
        ) as mock_klines, patch(
            'services.portfolio_service.PortfolioService.get_batch_prices',
            new_callable=AsyncMock,
        ) as mock_price:
            mock_clean.return_value = 0
            mock_enabled.return_value = [stock]
            mock_cache_get.return_value = {(stock.code, stock.timeframe): cached}
            mock_price.return_value = {'sh600000': 13.5}

            results = await DataService.get_monitor_data(refresh=True)

        assert len(results) == 1
        assert results[0]['current_price'] == 13.5
        assert results[0]['ema144'] == 9.0
        assert results[0]['ema188'] == 8.0
        assert results[0]['ema5'] == 10.5
        assert results[0]['eps_forecast'] == 1.2
        mock_cache_get.assert_awaited_once_with([('sh600000', '1d')], None)
        mock_price.assert_awaited_once_with(['sh600000'], force_refresh=True)
        mock_klines.assert_not_awaited()
        mock_save.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_only_new_monitor_rows_are_saved(self):
        cached_stock = SimpleNamespace(
            code='sh600000', name='Cached', timeframe='1d',
            reasonable_pe_min=15, reasonable_pe_max=20,
        )
        new_stock = SimpleNamespace(
            code='sz000001', name='New', timeframe='1d',
            reasonable_pe_min=15, reasonable_pe_max=20,
        )
        cached = SimpleNamespace(
            current_price=10.0, ema144=9.0, ema188=8.0,
            ema5=None, ema10=None, ema20=None, ema30=None, ema60=None,
            ema7=None, ema21=None, ema42=None, eps_forecast=1.2,
        )
        new_result = _monitor_result('sz000001', '1d')

        with patch(
            'repositories.cache_repository.MonitorDataCacheRepository.clean_old_data',
            new_callable=AsyncMock,
        ) as mock_clean, patch(
            'repositories.cache_repository.MonitorDataCacheRepository.get_batch_by_code_and_timeframe',
            new_callable=AsyncMock,
        ) as mock_batch, patch(
            'repositories.cache_repository.MonitorDataCacheRepository.save_batch',
            new_callable=AsyncMock,
        ) as mock_save, patch(
            'repositories.monitor_repository.MonitorStockRepository.get_enabled',
            new_callable=AsyncMock,
        ) as mock_enabled, patch(
            'repositories.kline_repository.KlineRepository.get_batch_by_codes',
            new_callable=AsyncMock,
        ) as mock_klines, patch(
            'services.portfolio_service.PortfolioService.get_batch_prices',
            new_callable=AsyncMock,
        ) as mock_price, patch(
            'services.data_service.DataService.process_monitor_stock_with_data',
            new_callable=AsyncMock,
        ) as mock_process, patch(
            'repositories.eps_cache_repository.EpsCacheRepository.get_batch',
            new_callable=AsyncMock,
        ) as mock_eps:
            mock_clean.return_value = 0
            mock_enabled.return_value = [cached_stock, new_stock]
            mock_batch.return_value = {(cached_stock.code, cached_stock.timeframe): cached}
            mock_klines.return_value = {}
            mock_price.return_value = {'sz000001': 12.0}
            mock_process.return_value = new_result
            mock_eps.return_value = {'sz000001': 2.5}

            results = await DataService.get_monitor_data()

        assert len(results) == 2
        mock_save.assert_awaited_once()
        saved_rows = mock_save.call_args.args[0]
        assert [row['code'] for row in saved_rows] == ['sz000001']
        assert saved_rows[0]['eps_forecast'] == 2.5


class TestKlineServiceState:
    @pytest.mark.asyncio
    async def test_duplicate_batch_update_skipped(self):
        original = dict(KlineService._update_state)
        KlineService._update_state['running'] = True
        try:
            with patch.object(KlineService, '_run_batch_update', new_callable=AsyncMock) as mock_run:
                result = await KlineService.batch_update_kline_async()
            assert result is False
            mock_run.assert_not_awaited()
        finally:
            KlineService._update_state.clear()
            KlineService._update_state.update(original)

    @pytest.mark.asyncio
    async def test_failed_batch_update_resets_status_and_invalidates_cache(self):
        original = dict(KlineService._update_state)
        KlineService._update_state.update({
            'running': False, 'started_at': None, 'finished_at': None,
            'success': None, 'message': None, 'processed': 0, 'succeeded': 0,
            'total': 0, 'force_update': None,
        })
        try:
            with patch.object(
                KlineService, '_run_batch_update', side_effect=RuntimeError('boom'),
            ), patch.object(KlineService, '_invalidate_caches', new_callable=AsyncMock) as mock_invalidate:
                with pytest.raises(RuntimeError):
                    await KlineService.batch_update_kline_async(force_update=True)

            status = KlineService.get_update_status()
            assert status['running'] is False
            assert status['success'] is False
            assert status['finished_at'] is not None
            mock_invalidate.assert_awaited_once()
        finally:
            KlineService._update_state.clear()
            KlineService._update_state.update(original)

    @pytest.mark.asyncio
    async def test_invalidate_caches_clears_db_and_memory(self):
        from api import monitor_routes

        monitor_routes._monitor_cache['data'] = {'stale': True}
        monitor_routes._monitor_cache['timestamp'] = 1.0
        with patch(
            'services.kline_service.MonitorDataCacheRepository.clear_all',
            new_callable=AsyncMock,
        ) as mock_clear:
            await KlineService._invalidate_caches()

        mock_clear.assert_awaited_once()
        assert monitor_routes._monitor_cache['data'] is None
        assert monitor_routes._monitor_cache['timestamp'] is None

    @pytest.mark.asyncio
    async def test_batch_save_failure_marks_batch_failed(self):
        frame = _daily_frame(1)
        fetch_result = lambda code, force_update, latest_date: (True, code, frame)

        with patch(
            'services.kline_service.KlineRepository.get_latest_dates_batch',
            new_callable=AsyncMock,
        ) as mock_latest, patch.object(
            KlineService, 'update_single_kline_async', new_callable=AsyncMock,
        ) as mock_update, patch(
            'services.kline_service.KlineRepository.save_all_batch',
            new_callable=AsyncMock,
        ) as mock_save, patch(
            'services.kline_service.KlineRepository.record_update',
            new_callable=AsyncMock,
        ) as mock_log:
            mock_latest.return_value = {}
            mock_update.side_effect = fetch_result
            mock_save.side_effect = RuntimeError('date type mismatch')

            result = await KlineService._process_batch(['600000', '000001'], max_concurrent=2, force_update=False)

        assert result.all_success is False
        assert result.success_count == 0
        assert result.succeeded_codes == []
        assert result.total == 2
        mock_log.assert_awaited_once_with(0, 2, 'failed')


class FakeResponse:
    def __init__(self, body):
        self.status = 200
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def text(self):
        return self._body


class FakeSession:
    def __init__(self, body):
        self.body = body
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse(self.body)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class TestFundamentalAnalysisHardening:
    @pytest.mark.asyncio
    async def test_chat_completions_payload_merges_rubric_and_limits_tokens(self, monkeypatch):
        monkeypatch.setenv('OPENAI_MAX_TOKENS', '1024')
        monkeypatch.setenv('OPENAI_TIMEOUT_SECONDS', '12')
        session = FakeSession(json.dumps({'choices': [{'message': {'content': 'report'}}]}))

        with patch('aiohttp.ClientSession', return_value=session):
            model, content = await FundamentalAnalysisService._call_llm_once(
                'https://llm.example/v1',
                'chat_completions',
                'test-model',
                'key',
                'system text',
                'rubric text',
                'user text',
            )

        assert model == 'test-model'
        assert content == 'report'
        url, kwargs = session.calls[0]
        assert url == 'https://llm.example/v1/chat/completions'
        payload = kwargs['json']
        assert payload['max_tokens'] == 1024
        roles = [message['role'] for message in payload['messages']]
        assert roles == ['system', 'user']
        assert 'system text' in payload['messages'][0]['content']
        assert 'rubric text' in payload['messages'][0]['content']
        assert payload['messages'][1]['content'] == 'user text'
        assert kwargs['timeout'].total == 12

    @pytest.mark.asyncio
    async def test_responses_payload_sets_max_output_tokens(self, monkeypatch):
        monkeypatch.setenv('OPENAI_MAX_TOKENS', '2048')
        session = FakeSession(json.dumps({'output_text': 'report'}))

        with patch('aiohttp.ClientSession', return_value=session):
            await FundamentalAnalysisService._call_llm_once(
                'https://llm.example/v1',
                'responses',
                'test-model',
                'key',
                'system text',
                'rubric text',
                'user text',
            )

        payload = session.calls[0][1]['json']
        assert payload['max_output_tokens'] == 2048
        assert session.calls[0][0] == 'https://llm.example/v1/responses'

    def test_financial_abstract_parser_sorts_filters_and_limits_periods(self):
        periods = [
            f'{year}-{month:02d}-30'
            for year in range(2023, 2027)
            for month in (3, 6, 9, 12)
        ]
        rows = [
            {
                '报告期': period,
                '营业总收入': f'{index}亿',
                '净利润': '--',
                '销售毛利率': None,
            }
            for index, period in enumerate(reversed(periods))
        ]
        rows.append({'报告期': 'invalid-date', '营业总收入': '1亿'})
        frame = pd.DataFrame(rows)

        parsed = FundamentalAnalysisService._parse_financial_reports(frame)

        assert len(parsed) == 12
        assert [row['报告期'] for row in parsed] == sorted(periods)[-12:]
        assert parsed[-1]['营业总收入'] == '0亿'
        assert '净利润' not in parsed[-1]
        assert '销售毛利率' not in parsed[-1]

    def test_input_payload_computes_valuation_and_dividend_yield(self):
        payload = FundamentalAnalysisService._build_input_payload(
            code='600900',
            stock_name='长江电力',
            financial_reports=[
                {'报告期': '2026-06-30', '营业总收入': '379.29亿'},
                {'报告期': '2026-09-30', '营业总收入': '630.56亿'},
            ],
            current_price=30.0,
            eps_forecast=1.4,
            pe_min=15,
            pe_max=20,
            dividend=0.84,
        )

        assert payload['latest_report_period'] == '2026-09-30'
        assert payload['period_count'] == 2
        assert payload['quote']['current_price'] == 30.0
        assert payload['valuation'] == {
            'eps_forecast': 1.4,
            'pe_forecast': 21.43,
            'reasonable_pe_min': 15.0,
            'reasonable_pe_max': 20.0,
            'reasonable_price_min': 21.0,
            'reasonable_price_max': 28.0,
            'valuation_status': '高估',
        }
        assert payload['dividend'] == {'ttm_per_share': 0.84, 'yield_pct': 2.8}

    def test_prompt_layers_target_fundamental_analysis_only(self):
        system_prompt, rubric, user_data = FundamentalAnalysisService._build_prompt_layers({
            'code': '600900',
            'latest_report_period': '2026-09-30',
            'period_count': 1,
        })

        assert '基本面分析' in system_prompt
        assert '不做短线价格行为' in system_prompt
        assert '盈利能力与成长质量' in rubric
        assert '2026-09-30' in user_data
        assert '基本面' in user_data

    @pytest.mark.asyncio
    async def test_generate_analysis_builds_fundamental_payload_and_stores_report(self):
        financial_reports = [
            {
                '报告期': '2026-09-30',
                '营业总收入': '630.56亿',
                '净利润': '263.44亿',
            }
        ]
        with patch.object(
            FundamentalAnalysisService,
            '_fetch_financial_abstract',
            new_callable=AsyncMock,
            return_value=financial_reports,
        ) as mock_financial, patch.object(
            FundamentalAnalysisService,
            '_resolve_stock_record',
            new_callable=AsyncMock,
            return_value=SimpleNamespace(name='长江电力'),
        ), patch(
            'services.fundamental_analysis_service.MonitorStockRepository.get_by_code',
            new_callable=AsyncMock,
            return_value=SimpleNamespace(name='长江电力', reasonable_pe_min=15, reasonable_pe_max=20),
        ), patch(
            'services.fundamental_analysis_service.PortfolioService.get_real_time_price_async',
            new_callable=AsyncMock,
            return_value=('sh600900', 30.0, None, None),
        ) as mock_price, patch(
            'services.fundamental_analysis_service.get_current_year_eps_forecast_async',
            new_callable=AsyncMock,
            return_value=1.4,
        ), patch(
            'services.fundamental_analysis_service.dividend_ttm',
            return_value=0.84,
        ), patch.object(
            FundamentalAnalysisService,
            '_call_llm',
            new_callable=AsyncMock,
            return_value=('test-model', '## 一、结论摘要\n基本面稳健'),
        ) as mock_llm, patch(
            'services.fundamental_analysis_service.AnalysisRepository.create_report',
            new_callable=AsyncMock,
            return_value=42,
        ) as mock_create:
            result = await FundamentalAnalysisService.generate_analysis('sh600900')

        mock_financial.assert_awaited_once_with('600900')
        mock_price.assert_awaited_once_with('sh600900')
        model_args = mock_llm.await_args.args
        assert '基本面分析' in model_args[0]
        assert '630.56亿' in model_args[2]
        kwargs = mock_create.await_args.kwargs
        assert kwargs['code'] == 'sh600900'
        assert kwargs['stock_name'] == '长江电力'
        assert kwargs['report_type'] == 'fundamental'
        assert kwargs['financial_period_count'] == 1
        assert kwargs['model_name'] == 'test-model'
        assert kwargs['input_payload']['code'] == 'sh600900'
        assert kwargs['input_payload']['valuation']['valuation_status'] == '高估'
        assert kwargs['input_payload']['dividend']['yield_pct'] == 2.8
        assert result['id'] == 42
        assert result['code'] == 'sh600900'
        assert result['report_type'] == 'fundamental'
        assert result['financial_period_count'] == 1
        assert result['latest_report_period'] == '2026-09-30'

    @pytest.mark.asyncio
    async def test_generate_analysis_validates_inputs_before_io(self):
        with patch.object(
            FundamentalAnalysisService,
            '_fetch_financial_abstract',
            new_callable=AsyncMock,
        ) as mock_financial:
            with pytest.raises(ValueError):
                await FundamentalAnalysisService.generate_analysis('not-a-code')
        mock_financial.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_list_reports_only_reads_fundamental_reports(self):
        report = {
            'id': 1,
            'code': 'sh600900',
            'stock_name': '长江电力',
            'report_type': 'fundamental',
            'financial_period_count': 12,
            'model_name': 'test-model',
        }
        with patch(
            'services.fundamental_analysis_service.AnalysisRepository.list_reports',
            new_callable=AsyncMock,
            return_value=[report],
        ) as mock_list:
            reports = await FundamentalAnalysisService.list_reports()

        mock_list.assert_awaited_once_with(limit=50, report_type='fundamental')
        assert reports[0]['financial_period_count'] == 12

    @pytest.mark.asyncio
    async def test_get_report_hides_legacy_price_action_reports(self):
        legacy = {'id': 1, 'code': 'sh600900', 'report_type': 'daily', 'financial_period_count': 60}
        with patch(
            'services.fundamental_analysis_service.AnalysisRepository.get_report',
            new_callable=AsyncMock,
            return_value=legacy,
        ):
            assert await FundamentalAnalysisService.get_report(1) is None

        report = {
            'id': 2,
            'code': 'sh600900',
            'stock_name': '长江电力',
            'report_type': 'fundamental',
            'financial_period_count': 12,
            'input_payload': {'latest_report_period': '2026-09-30'},
        }
        with patch(
            'services.fundamental_analysis_service.AnalysisRepository.get_report',
            new_callable=AsyncMock,
            return_value=report,
        ):
            loaded = await FundamentalAnalysisService.get_report(2)
        assert loaded['latest_report_period'] == '2026-09-30'
        assert loaded['financial_period_count'] == 12


def test_app_module_imports_cleanly():
    env = os.environ.copy()
    env['AUTO_UPDATE_KLINE'] = 'false'
    result = subprocess.run(
        [sys.executable, '-c', 'import app; assert app.app is not None'],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert result.returncode == 0, result.stderr
