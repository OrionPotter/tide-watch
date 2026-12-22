from unittest.mock import AsyncMock

import pytest

from services import market_data
from services.portfolio_service import PortfolioService


@pytest.fixture(autouse=True)
def reset_market_data_caches():
    market_data.reset_caches()
    yield
    market_data.reset_caches()


def _quote_fields(symbol, **overrides):
    fields = [''] * 50
    fields[0] = '1'
    fields[1] = '招商银行'
    fields[2] = '600036'
    fields[3] = '42.93'
    fields[4] = '42.40'
    fields[5] = '42.50'
    fields[6] = '12345'
    fields[30] = '20261222150000'
    fields[31] = '0.53'
    fields[32] = '1.25'
    fields[33] = '43.00'
    fields[34] = '42.30'
    fields[37] = '12345'
    fields[38] = '2.10'
    for key, value in overrides.items():
        fields[int(key)] = value
    return fields


def test_parse_tencent_quote_text_parses_valid_lines():
    fields = _quote_fields('sh600036')
    line = 'v_sh600036="' + '~'.join(fields) + '";'
    malformed = 'v_sz000001="1~平安银行~000001~0~10~";'
    quotes = market_data.parse_tencent_quote_text(line + '\n' + malformed + '\n<html>')
    assert list(quotes) == ['sh600036']
    quote = quotes['sh600036']
    assert quote['name'] == '招商银行'
    assert quote['price'] == 42.93
    assert quote['change_pct'] == 1.25
    assert quote['amount'] == 12345 * 10000
    assert quote['updated_at'] == '2026-12-22 15:00:00'


def test_parse_tencent_quote_text_derives_change_from_prev_close():
    fields = _quote_fields('sh600036', **{'31': '', '32': ''})
    line = 'v_sh600036="' + '~'.join(fields) + '";'
    quote = market_data.parse_tencent_quote_text(line)['sh600036']
    assert quote['change'] == pytest.approx(0.53)
    assert quote['change_pct'] == pytest.approx(1.25, abs=0.01)


def test_parse_intraday_payload_sorts_dedupes_and_builds_fallback_quote():
    payload = {
        'data': {
            'sh600036': {
                'm5': [
                    ['202612221005', 10.1, 10.2, 10.3, 10.0, 500],
                    ['202612221000', 10.0, 10.1, 10.2, 9.9, 400],
                    ['bad'],
                    ['202612221010', 10.2, 10.1, 10.1, 10.4, 300],
                ],
                'prec': 9.9,
            }
        }
    }
    result = market_data.parse_intraday_payload(payload, 'sh600036', '5m')
    assert result['label'] == '5分钟'
    assert result['source'] == 'tencent'
    assert [bar['time'] for bar in result['bars']] == ['2026-12-22 10:00', '2026-12-22 10:05']
    assert result['bars'][0]['close'] == 10.1
    quote = result['quote']
    assert quote['price'] == 10.2
    assert quote['prev_close'] == 9.9
    assert quote['change_pct'] == pytest.approx(3.03, abs=0.01)
    assert quote['updated_at'] == '2026-12-22 10:05'


def test_parse_intraday_payload_rejects_empty_or_unknown_timeframe():
    with pytest.raises(ValueError):
        market_data.parse_intraday_payload({'data': {'sh600036': {'m5': []}}}, 'sh600036', '5m')
    with pytest.raises(ValueError):
        market_data.parse_intraday_payload({'data': {}}, 'sh600036', '5m')
    with pytest.raises(ValueError):
        market_data.parse_intraday_payload({'data': {}}, 'sh600036', '2m')


def test_parse_daily_payload_extracts_qfqday_and_skips_invalid_rows():
    payload = {
        'data': {
            'sh600036': {
                'qfqday': [
                    ['2026-12-22', '42.50', '42.93', '43.00', '42.30', '720635'],
                    ['bad'],
                    ['2026-12-21', '42.00', '42.40', '42.60', '41.90', '600000'],
                    ['2026-12-20', '42.00', '42.40', '42.10', '41.90', '600000'],
                ]
            }
        }
    }
    bars = market_data.parse_daily_payload(payload, 'sh600036')
    assert [bar['date'] for bar in bars] == ['2026-12-21', '2026-12-22']
    assert bars[-1]['close'] == 42.93
    with pytest.raises(ValueError):
        market_data.parse_daily_payload({'data': {'sh600036': {'qfqday': []}}}, 'sh600036')


@pytest.mark.asyncio
async def test_get_quotes_falls_back_to_portfolio_prices(monkeypatch):
    def failing_get(*args, **kwargs):
        raise RuntimeError('network down')

    monkeypatch.setattr(market_data.requests, 'get', failing_get)
    fallback = AsyncMock(return_value={'sh600036': 10.5})
    monkeypatch.setattr(PortfolioService, 'get_batch_prices', fallback)
    quotes = await market_data.get_quotes(['600036', 'invalid-code'])
    assert list(quotes) == ['sh600036']
    assert quotes['sh600036']['price'] == 10.5
    assert quotes['sh600036']['change_pct'] is None
    assert list(await market_data.get_quotes(['sh600036'])) == ['sh600036']


@pytest.mark.asyncio
async def test_get_daily_bars_caches_and_force_refresh(monkeypatch):
    calls = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                'data': {
                    'sh600036': {
                        'qfqday': [
                            ['2026-12-21', '42.0', '42.4', '42.6', '41.9', '600'],
                            ['2026-12-22', '42.5', '42.93', '43.0', '42.3', '720'],
                        ]
                    }
                }
            }

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append((url, params, headers))
        return FakeResponse()

    monkeypatch.setattr(market_data.requests, 'get', fake_get)
    bars = await market_data.get_daily_bars('sh600036', 160)
    assert bars[-1]['close'] == 42.93
    assert len(calls) == 1
    await market_data.get_daily_bars('sh600036', 160)
    assert len(calls) == 1
    await market_data.get_daily_bars('sh600036', 160, force_refresh=True)
    assert len(calls) == 2
    assert 'day,,,160,qfq' in calls[0][1]['param']
    assert calls[0][2].get('Referer') == 'https://gu.qq.com/'


@pytest.mark.asyncio
async def test_get_daily_bars_falls_back_to_second_source(monkeypatch):
    calls = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                'data': {
                    'sh600036': {
                        'qfqday': [
                            ['2026-12-22', '42.5', '42.93', '43.0', '42.3', '720'],
                        ]
                    }
                }
            }

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append(url)
        if len(calls) == 1:
            raise RuntimeError('waf')
        return FakeResponse()

    monkeypatch.setattr(market_data.requests, 'get', fake_get)
    bars = await market_data.get_daily_bars('sh600036', 160)
    assert bars[-1]['close'] == 42.93
    assert len(calls) == 2
    assert 'proxy.finance.qq.com' in calls[0]
    assert 'web.ifzq.gtimg.cn' in calls[1]


def test_clean_rank_item_filters_invalid_entries():
    assert market_data._clean_rank_item('300308', '*ST测试', 10, 1, 1000) is None
    assert market_data._clean_rank_item('300308', '退市测试', 10, 1, 1000) is None
    assert market_data._clean_rank_item('12345', '有效', 10, 1, 1000) is None
    assert market_data._clean_rank_item('300308', '中际旭创', 0, 1, 1000) is None
    item = market_data._clean_rank_item('300308', '中际旭创', 401.43, -9.9, 1.7e10, 3.8, 1.2)
    assert item == {
        'code': 'sz300308',
        'name': '中际旭创',
        'price': 401.43,
        'change_pct': -9.9,
        'amount': 1.7e10,
        'turnover': 3.8,
        'volume_ratio': 1.2,
    }


def test_market_rank_falls_back_between_sources(monkeypatch):
    calls = []
    sample_item = {'code': 'sz300308', 'name': '中际旭创', 'price': 401.43, 'change_pct': -9.9, 'amount': 10.0}

    def failing_sina(limit):
        calls.append('sina')
        raise RuntimeError('sina down')

    def working_eastmoney(limit):
        calls.append('eastmoney')
        return [sample_item], 5582

    monkeypatch.setattr(market_data, '_request_sina_rank', failing_sina)
    monkeypatch.setattr(market_data, '_request_eastmoney_rank', working_eastmoney)
    items, total = market_data._request_market_rank(60)
    assert calls == ['sina', 'eastmoney']
    assert items == [sample_item]
    assert total == 5582


@pytest.mark.asyncio
async def test_market_rank_cache_and_sorting(monkeypatch):
    calls = []

    def fake_rank(limit):
        calls.append(limit)
        return ([
            {'code': 'sh600036', 'name': '招商银行', 'price': 42, 'change_pct': 1, 'amount': 100},
            {'code': 'sz300308', 'name': '中际旭创', 'price': 401, 'change_pct': -9, 'amount': 300},
        ], 5582)

    monkeypatch.setattr(market_data, '_request_market_rank', fake_rank)
    result = await market_data.get_market_ranked_symbols(limit=1)
    assert result['total'] == 5582
    assert [item['code'] for item in result['items']] == ['sz300308']
    await market_data.get_market_ranked_symbols(limit=1)
    assert calls == [1]
    await market_data.get_market_ranked_symbols(limit=1, force_refresh=True)
    assert calls == [1, 1]
