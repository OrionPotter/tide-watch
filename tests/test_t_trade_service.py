from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from repositories.portfolio_repository import StockRepository
from services import market_data, t_trade_service
from services.t_trade_service import TTradeService, analyze_bars
from utils.db import DatabaseUnavailableError


@pytest.fixture(autouse=True)
def reset_t_trade_caches():
    market_data.reset_caches()
    t_trade_service.reset_caches()
    yield
    market_data.reset_caches()
    t_trade_service.reset_caches()


def make_bars(closes):
    bars = []
    for index, close in enumerate(closes):
        previous = closes[index - 1] if index > 0 else close
        bars.append({
            'time': f'2026-12-{10 + index // 30:02d} {9 + (index % 30) // 6:02d}:{(index % 6) * 10:02d}',
            'open': round(previous, 3),
            'close': round(close, 3),
            'high': round(max(previous, close) + 0.05, 3),
            'low': round(min(previous, close) - 0.05, 3),
            'volume': 1000.0,
        })
    return bars


def flat_bars():
    return make_bars([10.0] * 200)


def buy_bars():
    return make_bars([9.0] * 170 + [10.0] * 30)


def make_payload(timeframe, bars, price, prev_close, change_pct):
    return {
        'code': 'sh600036',
        'timeframe': timeframe,
        'bars': bars,
        'quote': {
            'code': 'sh600036',
            'name': '招商银行',
            'price': price,
            'prev_close': prev_close,
            'change_pct': change_pct,
            'change': price - prev_close,
        },
        'fetched_at': '2026-12-22 15:00:05',
    }


def test_analyze_bars_marks_long_tunnel_zone_as_high_sell():
    analysis = analyze_bars(flat_bars(), '5m', {'price': 10.0, 'prev_close': 10.0, 'change_pct': 0.0})
    assert analysis['fast_tunnel'] == {'low': 10.0, 'high': 10.0}
    assert analysis['long_tunnel'] == {'low': 10.0, 'high': 10.0}
    assert analysis['long_relation']['code'] == 'in_zone'
    assert analysis['signal']['setup'] == 'sell'
    assert analysis['signal']['label'] == '高抛区'
    assert analysis['signal']['action_label'] == '高抛关注'
    assert analysis['signal']['tone'] == 'warning'
    assert analysis['has_long_tunnel'] is True
    assert len(analysis['chart_bars']) == 120
    assert set(analysis['chart_bars'][-1]) >= {'ema8', 'ema13', 'ema144', 'ema166'}


def test_analyze_bars_marks_fast_tunnel_as_buy_with_support_below():
    analysis = analyze_bars(buy_bars(), '5m', {'price': 10.0, 'prev_close': 9.8, 'change_pct': 2.04})
    assert analysis['long_relation']['code'] == 'support'
    assert analysis['long_tunnel']['high'] < 10.0
    assert analysis['signal']['setup'] == 'buy'
    assert analysis['signal']['label'] == '低吸区'
    assert analysis['signal']['action_label'] == '低吸机会'
    assert analysis['signal']['tone'] == 'success'
    assert analysis['signal']['score'] >= 76
    assert analysis['previous_low']['price'] == 9.95
    assert analysis['previous_low']['retest_status'] == 'confirmed'
    assert any('长隧道' in reason for reason in analysis['reasons'])


def test_analyze_bars_validates_timeframe_and_length():
    with pytest.raises(ValueError):
        analyze_bars(make_bars([10.0] * 200), '2m')
    with pytest.raises(ValueError):
        analyze_bars(make_bars([10.0] * 20), '5m')


def test_analyze_bars_reports_short_history_without_long_tunnel():
    bars = make_bars([10.0] * 40)
    analysis = analyze_bars(bars, '5m', {'price': 10.0, 'prev_close': 10.0, 'change_pct': 0.0})
    assert analysis['has_long_tunnel'] is False
    assert any('样本不足' in reason for reason in analysis['reasons'])


def test_evaluate_retest_states():
    previous_low = {'price': 9.95}
    bars = make_bars([9.8] * 5 + [10.0, 10.1, 10.2])
    bars[-1] = {**bars[-1], 'low': 9.94, 'high': 10.25}
    retest = t_trade_service._evaluate_retest(bars, 10.2, previous_low)
    assert retest['status'] == 'confirmed'
    broken = t_trade_service._evaluate_retest(bars, 9.8, previous_low)
    assert broken['status'] == 'broken'
    assert t_trade_service._evaluate_retest(bars, 10.2, None)['status'] == 'none'


@pytest.mark.asyncio
async def test_overview_sorts_buy_before_sell_and_summarizes(monkeypatch):
    holdings = [
        SimpleNamespace(code='sh600036', name='招商银行', cost_price=9.5, shares=1000),
        SimpleNamespace(code='sz000001', name='平安银行', cost_price=10.5, shares=500),
    ]
    monkeypatch.setattr(StockRepository, 'get_all', AsyncMock(return_value=holdings))
    monkeypatch.setattr(market_data, 'get_quotes', AsyncMock(return_value={
        'sh600036': {'price': 10.0, 'change_pct': 2.04},
        'sz000001': {'price': 10.0, 'change_pct': 0.0},
    }))

    async def fake_intraday(symbol, timeframe='5m', force_refresh=False):
        if symbol == 'sh600036':
            return make_payload(timeframe, buy_bars(), 10.0, 9.8, 2.04)
        return make_payload(timeframe, flat_bars(), 10.0, 10.0, 0.0)

    monkeypatch.setattr(market_data, 'get_intraday', fake_intraday)
    data = await TTradeService.get_overview(refresh=True)
    assert data['summary'] == {'total': 2, 'buy_count': 1, 'sell_count': 1, 'watch_count': 0}
    assert [item['code'] for item in data['holdings']] == ['sh600036', 'sz000001']
    first = data['holdings'][0]
    assert first['signal']['action_label'] == '低吸机会'
    assert first['market_value'] == 10000.0
    assert first['profit_pct'] == pytest.approx(5.26, abs=0.01)
    assert data['holdings'][1]['signal']['action_label'] == '高抛关注'


@pytest.mark.asyncio
async def test_overview_handles_empty_holdings_and_data_failures(monkeypatch):
    monkeypatch.setattr(StockRepository, 'get_all', AsyncMock(return_value=[]))
    empty = await TTradeService.get_overview(refresh=True)
    assert empty['holdings'] == []
    assert empty['summary']['total'] == 0

    t_trade_service.reset_caches()
    holdings = [SimpleNamespace(code='600036', name='招商银行', cost_price=9.5, shares=1000)]
    monkeypatch.setattr(StockRepository, 'get_all', AsyncMock(return_value=holdings))
    monkeypatch.setattr(market_data, 'get_quotes', AsyncMock(side_effect=RuntimeError('quotes down')))
    monkeypatch.setattr(market_data, 'get_intraday', AsyncMock(side_effect=RuntimeError('intraday down')))
    data = await TTradeService.get_overview(refresh=True)
    item = data['holdings'][0]
    assert item['code'] == 'sh600036'
    assert item['data_available'] is False
    assert item['signal']['label'] == '数据暂缺'
    assert data['summary']['watch_count'] == 1


@pytest.mark.asyncio
async def test_detail_returns_plan_timeframes_and_overall(monkeypatch):
    holdings = [SimpleNamespace(code='600036', name='招商银行', cost_price=9.5, shares=1000)]
    monkeypatch.setattr(StockRepository, 'get_all', AsyncMock(return_value=holdings))
    calls = []

    async def fake_intraday(symbol, timeframe='5m', force_refresh=False):
        calls.append((symbol, timeframe, force_refresh))
        return make_payload(timeframe, buy_bars(), 10.0, 9.8, 2.04)

    monkeypatch.setattr(market_data, 'get_intraday', fake_intraday)
    detail = await TTradeService.get_detail('600036', timeframe='15m', refresh=True)
    assert detail['timeframe'] == '15m'
    assert detail['timeframe_label'] == '15分钟'
    assert detail['holding']['code'] == 'sh600036'
    assert detail['analysis']['signal']['setup'] == 'buy'
    assert detail['overall']['action_label'] == '低吸机会'
    assert detail['overall']['tone'] == 'success'
    assert detail['plan']['buy_zone'] == {'low': 9.99, 'high': 10.0}
    assert detail['plan']['previous_low']['price'] == 9.95
    assert len(detail['plan']['steps']) == 3
    assert [item['timeframe'] for item in detail['timeframes']] == ['5m', '15m', '30m', '1h']
    assert len(calls) == 4

    detail_again = await TTradeService.get_detail('600036', timeframe='1h')
    assert detail_again['timeframe'] == '1h'
    assert len(calls) == 4


@pytest.mark.asyncio
async def test_detail_validation_and_errors(monkeypatch):
    monkeypatch.setattr(StockRepository, 'get_all', AsyncMock(return_value=[]))
    with pytest.raises(ValueError):
        await TTradeService.get_detail('600036', timeframe='2m')
    with pytest.raises(ValueError):
        await TTradeService.get_detail('invalid', timeframe='5m')
    with pytest.raises(ValueError):
        await TTradeService.get_detail('600036', timeframe='5m')

    holdings = [SimpleNamespace(code='sh600036', name='招商银行', cost_price=9.5, shares=1000)]
    monkeypatch.setattr(StockRepository, 'get_all', AsyncMock(return_value=holdings))
    monkeypatch.setattr(market_data, 'get_intraday', AsyncMock(side_effect=RuntimeError('down')))
    with pytest.raises(RuntimeError):
        await TTradeService.get_detail('600036', timeframe='5m', refresh=True)
