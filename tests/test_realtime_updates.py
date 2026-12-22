from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from services.data_service import DataService
from services.kline_service import KlineService

ROOT = Path(__file__).resolve().parents[1]


def _monitor_result(code='sh600000', price=12.5):
    return {
        'code': code,
        'name': 'Test',
        'current_price': price,
        'ema144': 11.0,
        'ema188': 10.0,
        'ema5': 10.5,
        'ema10': 10.6,
        'ema20': 10.7,
        'ema30': None,
        'ema60': None,
        'ema7': None,
        'ema21': None,
        'ema42': None,
        'eps_forecast': None,
        'timeframe': '1d',
        'reasonable_pe_min': 15,
        'reasonable_pe_max': 20,
    }


def test_pages_remove_manual_refresh_and_poll_fresh_data():
    index_html = (ROOT / 'templates' / 'index.html').read_text(encoding='utf-8')
    monitor_html = (ROOT / 'templates' / 'monitor.html').read_text(encoding='utf-8')

    for html in (index_html, monitor_html):
        assert '刷新数据' not in html
        assert 'refresh-btn' not in html
        assert 'AUTO_REFRESH_MS' in html
        assert 'visibilitychange' in html
        assert 'cache: \'no-store\'' in html

    assert '/api/dashboard?refresh=true' in index_html
    assert '/api/dashboard?wait=true' not in index_html
    assert 'rel="preload"' not in index_html
    assert 'preferCache' in index_html
    assert '/api/monitor?refresh=true' in monitor_html
    assert 'preferCache' in monitor_html
    assert 'update-kline-btn' not in monitor_html
    assert '更新 K 线' not in monitor_html
    assert '/api/monitor/update-kline' not in monitor_html


def test_monitor_page_displays_timeframe():
    monitor_html = (ROOT / 'templates' / 'monitor.html').read_text(encoding='utf-8')

    assert '<th class="text-center">周期</th>' in monitor_html
    assert "const timeframeMap = { '1d': '日线', '2d': '2日线', '3d': '3日线' };" in monitor_html
    assert 'timeframeBadge(item.timeframe)' in monitor_html
    assert 'colspan="9"' in monitor_html


def test_monitor_refresh_bypasses_route_cache(client):
    with patch(
        'services.monitor_service.MonitorService.get_enriched_monitor_data',
        new_callable=AsyncMock,
    ) as mock_get_data:
        mock_get_data.return_value = [{'code': 'sh600000'}]
        assert client.get('/api/monitor').status_code == 200
        assert client.get('/api/monitor').status_code == 200
        assert client.get('/api/monitor?refresh=true').status_code == 200
        assert client.get('/api/monitor?refresh=true').status_code == 200

    assert mock_get_data.await_count == 3
    assert mock_get_data.await_args.kwargs == {'refresh': True}


def test_dashboard_refresh_propagates_to_monitor_and_portfolio(client):
    summary = {
        'market_value': 0,
        'profit': 0,
        'annual_dividend': 0,
        'cost_dividend_yield': None,
    }
    with patch(
        'services.monitor_service.MonitorService.get_enriched_monitor_data',
        new_callable=AsyncMock,
    ) as mock_monitor, patch(
        'services.portfolio_service.PortfolioService.get_portfolio_data',
        new_callable=AsyncMock,
    ) as mock_portfolio:
        mock_monitor.return_value = []
        mock_portfolio.return_value = ([], summary)
        response = client.get('/api/dashboard?refresh=true')

    assert response.status_code == 200
    mock_monitor.assert_awaited_once_with(refresh=True)
    mock_portfolio.assert_awaited_once_with(refresh=True)


@pytest.mark.asyncio
async def test_refresh_monitor_data_skips_db_cache_and_fetches_fresh_quotes():
    stock = SimpleNamespace(
        code='sh600000',
        name='Test',
        timeframe='1d',
        reasonable_pe_min=15,
        reasonable_pe_max=20,
    )
    fresh = _monitor_result()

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
    ) as mock_price, patch(
        'services.data_service.DataService.process_monitor_stock_with_data',
        new_callable=AsyncMock,
    ) as mock_process, patch(
        'repositories.eps_cache_repository.EpsCacheRepository.get_batch',
        new_callable=AsyncMock,
    ) as mock_eps:
        mock_clean.return_value = 0
        mock_enabled.return_value = [stock]
        mock_cache_get.return_value = {}
        mock_klines.return_value = {}
        mock_price.return_value = {'sh600000': 12.5}
        mock_process.return_value = fresh
        mock_eps.return_value = {'sh600000': 1.5}

        results = await DataService.get_monitor_data(refresh=True)

    assert len(results) == 1
    assert results[0]['current_price'] == 12.5
    assert results[0]['eps_forecast'] == 1.5
    mock_cache_get.assert_awaited_once_with([('sh600000', '1d')], None)
    mock_price.assert_awaited_once_with(['sh600000'], force_refresh=True)
    mock_process.assert_awaited_once()
    mock_save.assert_awaited_once()


@pytest.mark.asyncio
async def test_kline_update_keeps_running_until_cache_invalidation_finishes():
    original = dict(KlineService._update_state)
    KlineService._update_state.update({
        'running': False,
        'started_at': None,
        'finished_at': None,
        'success': None,
        'message': None,
        'processed': 0,
        'succeeded': 0,
        'total': 0,
        'force_update': None,
    })
    observed = {}

    async def fake_invalidate():
        observed['running_during_invalidate'] = KlineService.get_update_status()['running']

    try:
        with patch.object(
            KlineService,
            '_run_batch_update',
            new_callable=AsyncMock,
            return_value=True,
        ), patch.object(
            KlineService,
            '_invalidate_caches',
            side_effect=fake_invalidate,
        ):
            assert await KlineService.batch_update_kline_async(force_update=True) is True

        assert observed['running_during_invalidate'] is True
        status = KlineService.get_update_status()
        assert status['running'] is False
        assert status['success'] is True
        assert status['finished_at'] is not None
    finally:
        KlineService._update_state.clear()
        KlineService._update_state.update(original)
