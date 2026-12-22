from types import SimpleNamespace
from unittest.mock import AsyncMock

import pandas as pd
import pytest

from repositories.kline_repository import KlineRepository
from repositories.monitor_repository import MonitorStockRepository
from repositories.portfolio_repository import StockRepository
from services import market_data, screener_service
from services.screener_service import ScreenerService, evaluate_macd, evaluate_stock, evaluate_volume_price
from utils.db import DatabaseUnavailableError


@pytest.fixture(autouse=True)
def reset_screener_caches():
    market_data.reset_caches()
    screener_service.reset_caches()
    yield
    market_data.reset_caches()
    screener_service.reset_caches()


def make_daily_bars(closes, volumes=None):
    bars = []
    for index, close in enumerate(closes):
        previous = closes[index - 1] if index > 0 else close
        volume = volumes[index] if volumes else 1000.0
        bars.append({
            'date': f'2026-{index // 28 + 1:02d}-{index % 28 + 1:02d}',
            'open': round(previous, 3),
            'close': round(close, 3),
            'high': round(max(previous, close) * 1.008, 3),
            'low': round(min(previous, close) * 0.992, 3),
            'volume': float(volume),
        })
    return bars


def golden_cross_bars():
    closes = [15 - index * 0.08 for index in range(55)] + [10.4, 10.8, 11.5]
    return make_daily_bars(closes), closes


def bullish_bars():
    closes = [10 + index * 0.015 for index in range(70)] + [11.1, 11.35, 11.7, 12.15, 12.75]
    volumes = [1000] * 74 + [2000]
    return make_daily_bars(closes, volumes), closes


def breakout_bars():
    closes = [10 + (index % 5) * 0.05 for index in range(39)] + [10.75]
    volumes = [1000] * 39 + [3200]
    return make_daily_bars(closes, volumes), closes


def pullback_bars():
    closes = [10.3] * 40 + [10.5 + index * 0.09 for index in range(10)] + [11.4, 11.25, 11.1, 11.05, 11.0]
    volumes = [1000] * 50 + [900, 700, 600, 500, 400]
    return make_daily_bars(closes, volumes), closes


def bars_to_frame(bars):
    return pd.DataFrame({
        '日期': [bar['date'] for bar in bars],
        '开盘': [bar['open'] for bar in bars],
        '收盘': [bar['close'] for bar in bars],
        '最高': [bar['high'] for bar in bars],
        '最低': [bar['low'] for bar in bars],
        'volume': [bar['volume'] for bar in bars],
    })


def test_evaluate_macd_golden_cross_matches_and_scores():
    bars, _ = golden_cross_bars()
    result = evaluate_macd('sh600000', '测试甲', bars, 'golden_cross')
    assert result is not None
    assert result['strategy'] == 'macd'
    assert result['mode'] == 'golden_cross'
    assert result['signal_label'] == '金叉启动'
    assert 80 <= result['score'] <= 98
    assert any('上穿 DEA' in reason for reason in result['reasons'])
    assert {chip['label'] for chip in result['metric_chips']} == {'DIF', 'DEA', '红柱', '量比'}
    assert result['data_date'] == bars[-1]['date']
    assert len(result['sparkline']) == 30


def test_evaluate_macd_bullish_matches_and_volume_variant_is_rejected():
    bars, _ = bullish_bars()
    result = evaluate_macd('sh600000', '测试甲', bars, 'bullish')
    assert result is not None
    assert result['mode'] == 'bullish'
    assert result['signal_label'] == '多头延续'
    assert result['score'] >= 90
    assert any('零轴上方' in reason for reason in result['reasons'])
    assert evaluate_macd('sh600000', '测试甲', bars, 'golden_cross') is None


def test_evaluate_volume_price_breakout_and_pullback():
    breakout, _ = breakout_bars()
    result = evaluate_volume_price('sh600000', '测试甲', breakout, 'breakout')
    assert result is not None
    assert result['strategy'] == 'volume_price'
    assert result['signal_label'] == '放量突破'
    assert result['score'] == 98
    assert any('突破近 20 日高点' in reason for reason in result['reasons'])
    assert result['metrics']['volume_ratio'] == 3.2

    pullback, _ = pullback_bars()
    result = evaluate_volume_price('sh600000', '测试甲', pullback, 'pullback')
    assert result is not None
    assert result['signal_label'] == '缩量回踩'
    assert result['score'] >= 80
    assert any('回撤' in reason for reason in result['reasons'])
    assert result['metrics']['volume_ratio'] == 0.54

    assert evaluate_volume_price('sh600000', '测试甲', breakout, 'pullback') is None
    assert evaluate_volume_price('sh600000', '测试甲', pullback, 'breakout') is None


def test_evaluate_requires_positive_latest_volume_and_unknown_strategy():
    closes = [10.3] * 40 + [10.5 + index * 0.09 for index in range(10)] + [11.4, 11.25, 11.1, 11.05, 11.0]
    volumes = [1000] * 50 + [900, 700, 600, 500, 0]
    bars = make_daily_bars(closes, volumes)
    assert evaluate_volume_price('sh600000', '测试甲', bars, 'pullback') is None
    with pytest.raises(ValueError):
        evaluate_stock('unknown', 'x', 'sh600000', '测试甲', bars)


def test_frame_to_bars_supports_english_columns_and_sorts():
    frame = pd.DataFrame([
        {'date': '2026-12-22', 'open': 10, 'close': 10.5, 'high': 10.6, 'low': 9.9, 'volume': 1000},
        {'date': '2026-12-21', 'open': 9.8, 'close': 10.0, 'high': 10.1, 'low': 9.7, 'volume': 900},
        {'date': 'bad'},
    ])
    bars = screener_service._frame_to_bars(frame)
    assert [bar['date'] for bar in bars] == ['2026-12-21', '2026-12-22']
    assert bars[-1]['close'] == 10.5


@pytest.mark.asyncio
async def test_screen_watchlist_uses_local_kline_and_caches(monkeypatch):
    breakout, _ = breakout_bars()
    pullback, _ = pullback_bars()
    monkeypatch.setattr(StockRepository, 'get_all', AsyncMock(return_value=[
        SimpleNamespace(code='600036', name='甲'),
        SimpleNamespace(code='sh600036', name='甲'),
    ]))
    monkeypatch.setattr(MonitorStockRepository, 'get_enabled', AsyncMock(return_value=[
        SimpleNamespace(code='sz000001', name='乙'),
    ]))
    batch = AsyncMock(return_value={
        'sh600036': bars_to_frame(breakout),
        'sz000001': bars_to_frame(pullback),
    })
    monkeypatch.setattr(KlineRepository, 'get_batch_by_codes', batch)

    data = await ScreenerService.screen('volume_price', 'breakout', 'watchlist', refresh=True)
    assert data['pool'] == 'watchlist'
    assert data['summary']['universe_size'] == 2
    assert data['summary']['scanned_count'] == 2
    assert data['summary']['matched_count'] == 1
    assert data['results'][0]['code'] == 'sh600036'
    assert data['results'][0]['rank'] == 1
    assert data['results'][0]['name'] == '甲'
    batch.assert_awaited_once_with(['sh600036', 'sz000001'], limit=160)

    await ScreenerService.screen('volume_price', 'breakout', 'watchlist')
    assert batch.await_count == 1

    await ScreenerService.screen('volume_price', 'pullback', 'watchlist', refresh=False)
    assert batch.await_count == 2
    assert batch.await_args_list[-1].args == (['sh600036', 'sz000001'],)


@pytest.mark.asyncio
async def test_screen_market_pool_loads_ranked_sample_and_falls_back(monkeypatch):
    breakout, _ = breakout_bars()
    short_bars = make_daily_bars([10.0] * 10)
    monkeypatch.setattr(market_data, 'get_market_ranked_symbols', AsyncMock(return_value={
        'items': [
            {'code': 'sh600036', 'name': '甲'},
            {'code': 'sz000001', 'name': '乙'},
        ],
        'total': 5582,
    }))

    async def fake_daily(code, count=160, force_refresh=False):
        if code == 'sh600036':
            return breakout
        return short_bars

    monkeypatch.setattr(market_data, 'get_daily_bars', fake_daily)
    data = await ScreenerService.screen('volume_price', 'breakout', 'market', refresh=True)
    assert data['pool'] == 'market'
    assert data['summary']['total_market'] == 5582
    assert data['summary']['universe_size'] == 2
    assert data['summary']['scanned_count'] == 1
    assert data['summary']['matched_count'] == 1
    assert data['summary']['fallback'] is False
    assert data['results'][0]['code'] == 'sh600036'

    screener_service.reset_caches()
    monkeypatch.setattr(market_data, 'get_market_ranked_symbols', AsyncMock(side_effect=RuntimeError('rank down')))
    monkeypatch.setattr(ScreenerService, '_load_watchlist_universe', AsyncMock(return_value={
        'items': [{'code': 'sh600036', 'name': '甲', 'bars': breakout}],
        'universe_size': 1,
        'total_market': 0,
        'note': 'watch pool',
    }))
    fallback = await ScreenerService.screen('volume_price', 'breakout', 'market', refresh=True)
    assert fallback['pool'] == 'watchlist'
    assert fallback['requested_pool'] == 'market'
    assert fallback['summary']['fallback'] is True
    assert '回退' in fallback['summary']['universe_note']
    assert fallback['results'][0]['code'] == 'sh600036'


@pytest.mark.asyncio
async def test_screen_watchlist_fetches_missing_daily_bars(monkeypatch):
    breakout, _ = breakout_bars()
    monkeypatch.setattr(StockRepository, 'get_all', AsyncMock(return_value=[
        SimpleNamespace(code='sh600036', name='甲'),
        SimpleNamespace(code='sz000001', name='乙'),
    ]))
    monkeypatch.setattr(MonitorStockRepository, 'get_enabled', AsyncMock(return_value=[]))
    monkeypatch.setattr(KlineRepository, 'get_batch_by_codes', AsyncMock(return_value={
        'sh600036': bars_to_frame(breakout),
    }))
    fetch = AsyncMock(return_value=breakout)
    monkeypatch.setattr(market_data, 'get_daily_bars', fetch)
    data = await ScreenerService.screen('volume_price', 'breakout', 'watchlist', refresh=True)
    fetch.assert_awaited_once_with('sz000001', 160, force_refresh=True)
    assert data['summary']['matched_count'] == 2


@pytest.mark.asyncio
async def test_screen_validation_and_watchlist_error(monkeypatch):
    with pytest.raises(ValueError):
        await ScreenerService.screen('unknown', None, 'watchlist')
    with pytest.raises(ValueError):
        await ScreenerService.screen('macd', 'bad', 'watchlist')
    with pytest.raises(ValueError):
        await ScreenerService.screen('macd', 'golden_cross', 'all')

    monkeypatch.setattr(StockRepository, 'get_all', AsyncMock(side_effect=DatabaseUnavailableError('db down')))
    monkeypatch.setattr(MonitorStockRepository, 'get_enabled', AsyncMock(return_value=[]))
    with pytest.raises(DatabaseUnavailableError):
        await ScreenerService.screen('macd', 'golden_cross', 'watchlist', refresh=True)
