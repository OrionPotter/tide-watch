from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import register_page_routes
from utils.api_helpers import INTERNAL_ERROR_MESSAGE
from utils.db import DatabaseUnavailableError

ROOT = Path(__file__).resolve().parents[1]
TT_SERVICE = 'services.t_trade_service.TTradeService'
SCREENER_SERVICE = 'services.screener_service.ScreenerService'


def test_t_trade_overview_route_success_and_errors(client):
    data = {'holdings': [], 'summary': {'total': 0}}
    with patch(f'{TT_SERVICE}.get_overview', new_callable=AsyncMock) as mock_overview:
        mock_overview.return_value = data
        response = client.get('/api/t-trade/overview')
        assert response.status_code == 200
        body = response.json()
        assert body['status'] == 'success'
        assert body['data'] == data
        mock_overview.assert_awaited_once_with(refresh=False)

        client.get('/api/t-trade/overview?refresh=true')
        assert mock_overview.await_args.kwargs == {'refresh': True}

        mock_overview.side_effect = ValueError('bad')
        assert client.get('/api/t-trade/overview').status_code == 400

        mock_overview.side_effect = DatabaseUnavailableError('db down')
        response = client.get('/api/t-trade/overview')
        assert response.status_code == 503

        mock_overview.side_effect = RuntimeError('boom')
        response = client.get('/api/t-trade/overview')
        assert response.status_code == 500
        assert response.json()['detail'] == INTERNAL_ERROR_MESSAGE


def test_t_trade_detail_route_success_and_errors(client):
    detail = {'timeframe': '15m', 'analysis': {'signal': {'setup': 'buy'}}}
    with patch(f'{TT_SERVICE}.get_detail', new_callable=AsyncMock) as mock_detail:
        mock_detail.return_value = detail
        response = client.get('/api/t-trade/detail?code=600036&timeframe=15m&refresh=true')
        assert response.status_code == 200
        assert response.json()['data'] == detail
        mock_detail.assert_awaited_once_with('600036', timeframe='15m', refresh=True)

        mock_detail.side_effect = ValueError('该股票不在当前持仓中')
        response = client.get('/api/t-trade/detail?code=600036&timeframe=5m')
        assert response.status_code == 400
        assert response.json()['detail'] == '该股票不在当前持仓中'

        mock_detail.side_effect = RuntimeError('分时行情暂时不可用')
        response = client.get('/api/t-trade/detail?code=600036&timeframe=5m')
        assert response.status_code == 502

        mock_detail.side_effect = DatabaseUnavailableError('db down')
        assert client.get('/api/t-trade/detail?code=600036&timeframe=5m').status_code == 503

    assert client.get('/api/t-trade/detail?timeframe=5m').status_code == 422


def test_screener_route_success_defaults_and_errors(client):
    data = {'results': [], 'summary': {'matched_count': 0}}
    with patch(f'{SCREENER_SERVICE}.screen', new_callable=AsyncMock) as mock_screen:
        mock_screen.return_value = data
        response = client.get('/api/screener')
        assert response.status_code == 200
        body = response.json()
        assert body['status'] == 'success'
        assert body['data'] == data
        mock_screen.assert_awaited_once_with(
            strategy='macd', mode=None, pool='watchlist', refresh=False,
        )

        client.get('/api/screener?strategy=volume_price&mode=pullback&pool=market&refresh=true')
        assert mock_screen.await_args.kwargs == {
            'strategy': 'volume_price',
            'mode': 'pullback',
            'pool': 'market',
            'refresh': True,
        }

        mock_screen.side_effect = ValueError('不支持的策略模式')
        response = client.get('/api/screener?mode=bad')
        assert response.status_code == 400
        assert response.json()['detail'] == '不支持的策略模式'

        mock_screen.side_effect = RuntimeError('选股池不可用')
        assert client.get('/api/screener').status_code == 502

        mock_screen.side_effect = DatabaseUnavailableError('db down')
        assert client.get('/api/screener').status_code == 503


def test_new_page_templates_render_with_local_assets_and_navigation():
    app = FastAPI()
    register_page_routes(app)
    client = TestClient(app)

    tt_response = client.get('/t-trade')
    assert tt_response.status_code == 200
    tt_html = tt_response.text
    assert '做T助手' in tt_html
    assert '只做正T' in tt_html
    assert '/static/t-trade.css' in tt_html
    assert '/static/navigation.css' in tt_html
    assert 'href="/t-trade" aria-current="page"' in tt_html
    assert 'href="/screener"' in tt_html
    assert 'cdn.bootcdn.net' not in tt_html

    screener_response = client.get('/screener')
    assert screener_response.status_code == 200
    screener_html = screener_response.text
    assert '选股中心' in screener_html
    assert 'MACD 策略' in screener_html
    assert '量价关系' in screener_html
    assert '/static/screener.css' in screener_html
    assert 'href="/screener" aria-current="page"' in screener_html
    assert 'href="/t-trade"' in screener_html
    assert 'cdn.bootcdn.net' not in screener_html


def test_new_pages_have_static_assets_on_disk():
    for name in ('t-trade.css', 'screener.css'):
        path = ROOT / 'static' / name
        assert path.is_file()
        content = path.read_text(encoding='utf-8')
        assert 'cdn.bootcdn.net' not in content
