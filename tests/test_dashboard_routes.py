from unittest.mock import AsyncMock, patch

from services.dashboard_service import DashboardService
from utils.api_helpers import INTERNAL_ERROR_MESSAGE


class TestDashboardRoutes:
    def test_get_dashboard_success(self, client):
        monitor_stocks = [
            {
                'code': 'sh600519',
                'name': '贵州茅台',
                'score': 85,
                'is_focus': True,
                'is_buy_candidate': True,
                'is_risk_stock': False,
                'is_holding': True,
                'current_price': 1688.0,
                'action_label': '分批买入',
                'risk_level': 'low',
                'reason_tags': ['低估', '多头'],
            }
        ]
        portfolio_rows = [
            {
                'code': 'sh600519',
                'name': '贵州茅台',
                'current_price': 1688.0,
                'cost_price': 1500.0,
                'market_value': 84400.0,
                'profit': 9400.0,
            }
        ]
        portfolio_summary = {
            'market_value': 100000.0,
            'profit': 8000.0,
            'annual_dividend': 1200.0,
        }

        with patch('services.monitor_service.MonitorService.get_enriched_monitor_data', new_callable=AsyncMock) as mock_monitor, \
             patch('services.portfolio_service.PortfolioService.get_portfolio_data', new_callable=AsyncMock) as mock_portfolio:
            mock_monitor.return_value = monitor_stocks
            mock_portfolio.return_value = (portfolio_rows, portfolio_summary)

            response = client.get('/api/dashboard')

            assert response.status_code == 200
            payload = response.json()
            assert payload['status'] == 'success'
            assert payload['data']['portfolio_summary']['market_value'] == 100000.0
            assert payload['data']['portfolio_rows'][0]['code'] == 'sh600519'
            assert payload['data']['focus_stocks'][0]['name'] == '贵州茅台'
            assert payload['data']['system_status'] == {
                'holding_count': 1,
                'monitor_count': 1,
                'focus_count': 1,
            }
            mock_monitor.assert_called_once()
            mock_portfolio.assert_called_once_with(refresh=False)

    def test_get_dashboard_failure(self, client):
        with patch('services.monitor_service.MonitorService.get_enriched_monitor_data', new_callable=AsyncMock) as mock_monitor, \
             patch('services.portfolio_service.PortfolioService.get_portfolio_data', new_callable=AsyncMock) as mock_portfolio:
            mock_monitor.side_effect = RuntimeError('dashboard failed')
            mock_portfolio.return_value = ([], {})

            response = client.get('/api/dashboard')

            assert response.status_code == 500
            assert response.json()['detail'] == INTERNAL_ERROR_MESSAGE

    def test_focus_stocks_fill_to_six_by_score(self):
        monitor_stocks = [
            {
                'code': f'sh60000{index}',
                'name': f'Stock {index}',
                'score': 30 + index,
                'is_focus': False,
                'is_buy_candidate': False,
                'is_risk_stock': False,
                'is_holding': False,
            }
            for index in range(8)
        ]
        monitor_stocks[0].update({'score': 50, 'is_focus': True})
        monitor_stocks[1].update({'score': 40, 'is_focus': True})

        payload = DashboardService.build_payload(monitor_stocks, [], {})

        assert len(payload['focus_stocks']) == 6
        assert [stock['code'] for stock in payload['focus_stocks']] == [
            'sh600000',
            'sh600001',
            'sh600007',
            'sh600006',
            'sh600005',
            'sh600004',
        ]
        assert payload['system_status']['focus_count'] == 6
