from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from utils.api_helpers import DATABASE_UNAVAILABLE_MESSAGE
from utils.db import DatabaseUnavailableError


class TestPortfolioValidation:
    @pytest.mark.parametrize('payload', [
        {'code': 'abc', 'name': 'Test', 'cost_price': 10, 'shares': 100},
        {'code': 'sh600000', 'name': '   ', 'cost_price': 10, 'shares': 100},
        {'code': 'sh600000', 'name': 'Test', 'cost_price': 0, 'shares': 100},
        {'code': 'sh600000', 'name': 'Test', 'cost_price': -1, 'shares': 100},
        {'code': 'sh600000', 'name': 'Test', 'cost_price': float('nan'), 'shares': 100},
        {'code': 'sh600000', 'name': 'Test', 'cost_price': float('inf'), 'shares': 100},
        {'code': 'sh600000', 'name': 'Test', 'cost_price': 10, 'shares': 0},
        {'code': 'sh600000', 'name': 'Test', 'cost_price': 10, 'shares': -100},
        {'code': 'sh600000', 'name': 'Test', 'cost_price': 10, 'shares': 1.5},
    ])
    def test_create_rejects_invalid_payload(self, client, payload):
        with patch('repositories.portfolio_repository.StockRepository.add', new_callable=AsyncMock) as mock_add:
            response = client.post('/api/portfolio', json=payload)
        assert response.status_code == 422
        mock_add.assert_not_awaited()

    def test_create_normalizes_code_and_name(self, client):
        payload = {'code': ' 600000 ', 'name': ' Test ', 'cost_price': 10.5, 'shares': 100}
        with patch('repositories.portfolio_repository.StockRepository.add', new_callable=AsyncMock) as mock_add:
            mock_add.return_value = (True, 'created')
            response = client.post('/api/portfolio', json=payload)
        assert response.status_code == 200
        mock_add.assert_awaited_once_with('sh600000', 'Test', 10.5, 100)

    @pytest.mark.parametrize('payload', [
        {'cost_price': 0},
        {'cost_price': float('nan')},
        {'shares': 0},
        {'shares': -1},
        {'name': '   '},
    ])
    def test_update_rejects_invalid_values(self, client, payload):
        response = client.put('/api/portfolio/sh600000', json=payload)
        assert response.status_code == 422

    def test_update_rejects_empty_and_null_payload(self, client):
        assert client.put('/api/portfolio/sh600000', json={}).status_code == 400
        assert client.put('/api/portfolio/sh600000', json={'name': None}).status_code == 400


class TestMonitorValidation:
    @pytest.mark.parametrize('payload', [
        {'code': 'sh600000', 'name': 'Test', 'timeframe': 'daily', 'reasonable_pe_min': 15, 'reasonable_pe_max': 20},
        {'code': 'sh600000', 'name': 'Test', 'timeframe': '1d', 'reasonable_pe_min': 20, 'reasonable_pe_max': 15},
        {'code': 'sh600000', 'name': 'Test', 'timeframe': '1d', 'reasonable_pe_min': 15, 'reasonable_pe_max': 15},
        {'code': 'sh600000', 'name': 'Test', 'timeframe': '1d', 'reasonable_pe_min': 0, 'reasonable_pe_max': 20},
        {'code': 'sh600000', 'name': 'Test', 'timeframe': '1d', 'reasonable_pe_min': 15, 'reasonable_pe_max': float('nan')},
        {'code': 'bad', 'name': 'Test', 'timeframe': '1d', 'reasonable_pe_min': 15, 'reasonable_pe_max': 20},
        {'code': 'sh600000', 'name': '  ', 'timeframe': '1d', 'reasonable_pe_min': 15, 'reasonable_pe_max': 20},
    ])
    def test_create_rejects_invalid_payload(self, client, payload):
        with patch('services.monitor_service.MonitorService.create_monitor_stock', new_callable=AsyncMock) as mock_create:
            response = client.post('/api/monitor/stocks', json=payload)
        assert response.status_code == 422
        mock_create.assert_not_awaited()

    def test_create_normalizes_payload(self, client):
        payload = {
            'code': ' 600000 ',
            'name': ' Test ',
            'timeframe': '1d',
            'reasonable_pe_min': 15,
            'reasonable_pe_max': 20,
        }
        with patch('services.monitor_service.MonitorService.create_monitor_stock', new_callable=AsyncMock) as mock_create:
            mock_create.return_value = (True, 'created')
            response = client.post('/api/monitor/stocks', json=payload)
        assert response.status_code == 200
        mock_create.assert_awaited_once_with('sh600000', 'Test', '1d', 15.0, 20.0)

    def test_partial_update_validates_effective_pe_range(self, client):
        existing = SimpleNamespace(reasonable_pe_min=15.0, reasonable_pe_max=20.0)
        with patch('repositories.monitor_repository.MonitorStockRepository.get_by_code', new_callable=AsyncMock) as mock_get, \
             patch('repositories.monitor_repository.MonitorStockRepository.update', new_callable=AsyncMock) as mock_update:
            mock_get.return_value = existing
            response = client.put('/api/monitor/stocks/sh600000', json={'reasonable_pe_max': 12})

        assert response.status_code == 400
        assert '上限必须大于下限' in response.json()['detail']
        mock_update.assert_not_awaited()

    def test_partial_update_allows_valid_effective_pe_range(self, client):
        existing = SimpleNamespace(reasonable_pe_min=15.0, reasonable_pe_max=20.0)
        with patch('repositories.monitor_repository.MonitorStockRepository.get_by_code', new_callable=AsyncMock) as mock_get, \
             patch('repositories.monitor_repository.MonitorStockRepository.update', new_callable=AsyncMock) as mock_update:
            mock_get.return_value = existing
            mock_update.return_value = True
            response = client.put('/api/monitor/stocks/sh600000', json={'reasonable_pe_max': 25})

        assert response.status_code == 200
        assert mock_update.await_args.kwargs['reasonable_pe_max'] == 25.0

    @pytest.mark.parametrize('payload', [
        {'name': 'Test', 'timeframe': 'daily', 'reasonable_pe_min': 15, 'reasonable_pe_max': 20},
        {'name': 'Test', 'timeframe': '1d', 'reasonable_pe_min': 20, 'reasonable_pe_max': 15},
        {'name': 'Test', 'timeframe': '1d', 'reasonable_pe_min': -1, 'reasonable_pe_max': 20},
    ])
    def test_admin_create_rejects_invalid_monitor_stock(self, client, payload):
        response = client.post('/api/admin/monitor-stocks', json=dict(payload, code='sh600000'))
        assert response.status_code == 422

    @pytest.mark.parametrize('payload', [
        {'code': 'sh600000', 'name': 'Test', 'cost_price': float('nan'), 'shares': 100},
        {'code': 'sh600000', 'name': 'Test', 'cost_price': 10, 'shares': 0},
        {'code': 'bad', 'name': 'Test', 'cost_price': 10, 'shares': 100},
    ])
    def test_admin_create_rejects_invalid_portfolio_stock(self, client, payload):
        response = client.post('/api/admin/stocks', json=payload)
        assert response.status_code == 422


class TestAnalysisValidation:
    @pytest.mark.parametrize('payload', [
        {'code': 'sh600900', 'period': 'hourly', 'count': 60},
        {'code': 'sh600900', 'period': 'daily', 'count': 10},
        {'code': 'sh600900', 'period': 'daily', 'count': 251},
    ])
    def test_create_rejects_invalid_payload(self, client, payload):
        with patch('services.price_action_service.PriceActionService.generate_analysis', new_callable=AsyncMock) as mock_generate:
            response = client.post('/api/analysis', json=payload)
        assert response.status_code == 422
        mock_generate.assert_not_awaited()


class TestDatabaseUnavailablePropagation:
    def test_portfolio_returns_503(self, client):
        with patch('services.portfolio_service.PortfolioService.get_portfolio_data', new_callable=AsyncMock) as mock_get:
            mock_get.side_effect = DatabaseUnavailableError('down')
            response = client.get('/api/portfolio')
        assert response.status_code == 503
        assert response.json()['detail'] == DATABASE_UNAVAILABLE_MESSAGE

    def test_monitor_returns_503(self, client):
        with patch('services.monitor_service.MonitorService.get_enriched_monitor_data', new_callable=AsyncMock) as mock_get:
            mock_get.side_effect = DatabaseUnavailableError('down')
            response = client.get('/api/monitor')
        assert response.status_code == 503
        assert response.json()['detail'] == DATABASE_UNAVAILABLE_MESSAGE

    def test_monitor_stocks_returns_503(self, client):
        with patch('services.monitor_service.MonitorService.get_all_monitor_stocks', new_callable=AsyncMock) as mock_get:
            mock_get.side_effect = DatabaseUnavailableError('down')
            response = client.get('/api/monitor/stocks')
        assert response.status_code == 503

    def test_stock_list_returns_503(self, client):
        with patch('services.stock_list_service.StockListService.get_all_stocks_async', new_callable=AsyncMock) as mock_get:
            mock_get.side_effect = DatabaseUnavailableError('down')
            response = client.get('/api/stock-list')
        assert response.status_code == 503
        assert response.json()['detail'] == DATABASE_UNAVAILABLE_MESSAGE

    def test_dashboard_returns_503(self, client):
        with patch('services.monitor_service.MonitorService.get_enriched_monitor_data', new_callable=AsyncMock) as mock_monitor, \
             patch('services.portfolio_service.PortfolioService.get_portfolio_data', new_callable=AsyncMock) as mock_portfolio:
            mock_monitor.return_value = []
            mock_portfolio.side_effect = DatabaseUnavailableError('down')
            response = client.get('/api/dashboard')
        assert response.status_code == 503
        assert response.json()['detail'] == DATABASE_UNAVAILABLE_MESSAGE

    def test_export_stocks_returns_503(self, client):
        with patch('repositories.monitor_repository.MonitorStockRepository.get_enabled', new_callable=AsyncMock) as mock_get:
            mock_get.side_effect = DatabaseUnavailableError('down')
            response = client.get('/api/tools/export-kline/stocks')
        assert response.status_code == 503

    def test_analysis_returns_503(self, client):
        with patch('services.price_action_service.PriceActionService.generate_analysis', new_callable=AsyncMock) as mock_generate:
            mock_generate.side_effect = DatabaseUnavailableError('down')
            response = client.post('/api/analysis', json={'code': 'sh600900', 'period': 'daily', 'count': 60})
        assert response.status_code == 503
        assert response.json()['detail'] == DATABASE_UNAVAILABLE_MESSAGE
