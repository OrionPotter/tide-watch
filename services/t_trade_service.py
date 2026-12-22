from __future__ import annotations

import asyncio
import math
import time

from repositories.portfolio_repository import StockRepository
from services import market_data
from utils.indicators import ema_series
from utils.logger import get_logger
from utils.stock_code import try_normalize_stock_code

logger = get_logger('t_trade_service')

TIMEFRAME_ORDER = ('5m', '15m', '30m', '1h')
TIMEFRAMES = {
    key: market_data.TIMEFRAMES[key]
    for key in TIMEFRAME_ORDER
}

STRATEGY_INFO = {
    'name': '正T · 低吸高抛',
    'description': '只做正T：先在支撑区低吸，再在阻力区高抛同一批筹码；不做先卖后买的反T。',
    'fast_tunnel': 'EMA8 / EMA13',
    'long_tunnel': 'EMA144 / EMA166',
}

_CACHE_SECONDS = 12.0
_overview_cache: dict[str, object] = {'expiry': 0.0, 'data': None}
_detail_cache: dict[str, tuple[float, dict]] = {}


def reset_caches() -> None:
    _overview_cache.update({'expiry': 0.0, 'data': None})
    _detail_cache.clear()


def _round(value, digits=2):
    if value is None:
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return round(number, digits)


def _pct_change(current, previous):
    if current is None or previous is None or previous <= 0:
        return None
    return (float(current) / float(previous) - 1) * 100


def _find_previous_low(bars: list[dict], price: float) -> dict | None:
    if len(bars) < 8:
        return None
    max_span = 120
    first_allowed = max(3, len(bars) - 1 - max_span)
    last_allowed = len(bars) - 4
    pivots = []
    for index in range(first_allowed, last_allowed + 1):
        low = float(bars[index]['low'])
        window = bars[index - 3:index + 4]
        if low <= min(float(item['low']) for item in window) + 1e-9:
            pivots.append((index, low))

    eligible = [
        (index, low)
        for index, low in pivots
        if price * 0.90 <= low <= price * 1.002
    ]
    if eligible:
        index, low = max(eligible, key=lambda item: (item[1], item[0]))
    else:
        fallback = [
            (index, float(bars[index]['low']))
            for index in range(max(0, len(bars) - 30), len(bars) - 3)
            if price * 0.85 <= float(bars[index]['low']) <= price * 1.002
        ]
        if not fallback:
            return None
        index, low = min(fallback, key=lambda item: (item[1], -item[0]))

    return {
        'price': _round(low, 2),
        'time': bars[index]['time'],
        'distance_pct': _round((price / low - 1) * 100, 2),
        'index': index,
    }


def _evaluate_retest(bars: list[dict], price: float, previous_low: dict | None) -> dict:
    if not previous_low:
        return {
            'status': 'none',
            'label': '暂无前低参考',
            'tone': 'gray',
            'touched': False,
        }
    level = float(previous_low['price'])
    recent = bars[-4:]
    touched = any(
        float(bar['low']) <= level * 1.012 and float(bar['high']) >= level * 0.995
        for bar in recent
    )
    if price < level * 0.995:
        status, label, tone = 'broken', '前低失守', 'danger'
    elif touched and price > level * 1.002:
        status, label, tone = 'confirmed', '回踩前低企稳', 'success'
    elif any(float(bar['low']) <= level * 1.015 for bar in recent) and price > level * 0.995:
        status, label, tone = 'testing', '回踩前低中', 'primary'
    elif price <= level * 1.02:
        status, label, tone = 'near', '接近前低', 'primary'
    else:
        status, label, tone = 'away', '前低在下方', 'gray'
    return {'status': status, 'label': label, 'tone': tone, 'touched': touched}


def _chart_bars(bars, series, max_bars=120):
    start = max(0, len(bars) - max_bars)
    result = []
    for index in range(start, len(bars)):
        bar = bars[index]
        result.append({
            'time': bar['time'],
            'open': _round(bar['open'], 3),
            'high': _round(bar['high'], 3),
            'low': _round(bar['low'], 3),
            'close': _round(bar['close'], 3),
            'volume': _round(bar['volume'], 2),
            'ema8': _round(series['ema8'][index], 4),
            'ema13': _round(series['ema13'][index], 4),
            'ema144': _round(series['ema144'][index], 4),
            'ema166': _round(series['ema166'][index], 4),
        })
    return result


def analyze_bars(bars: list[dict], timeframe: str = '5m', quote: dict | None = None) -> dict:
    if timeframe not in TIMEFRAMES:
        raise ValueError('不支持的分时周期')
    if len(bars) < 30:
        raise ValueError('分时 K 线数量不足')

    closes = [float(bar['close']) for bar in bars]
    series = {
        'ema8': ema_series(closes, 8),
        'ema13': ema_series(closes, 13),
        'ema144': ema_series(closes, 144),
        'ema166': ema_series(closes, 166),
    }
    ema8 = series['ema8'][-1]
    ema13 = series['ema13'][-1]
    ema144 = series['ema144'][-1]
    ema166 = series['ema166'][-1]

    quote = quote or {}
    quote_price = quote.get('price')
    price = float(quote_price) if quote_price is not None and math.isfinite(float(quote_price)) and float(quote_price) > 0 else closes[-1]
    prev_close = quote.get('prev_close')
    if quote.get('change_pct') is not None and math.isfinite(float(quote.get('change_pct'))):
        change_pct = float(quote['change_pct'])
    else:
        change_pct = _pct_change(price, float(prev_close)) if prev_close else (
            _pct_change(closes[-1], closes[-2]) if len(closes) > 1 else None
        )
    change = quote.get('change')
    if change is None and change_pct is not None:
        base = price / (1 + change_pct / 100) if change_pct != -100 else None
        change = price - base if base else None

    fast_low, fast_high = sorted((ema8, ema13))
    long_low, long_high = sorted((ema144, ema166))
    has_long_tunnel = len(bars) >= 166

    if price > long_high * 1.002:
        long_relation = {'code': 'support', 'label': '长隧道在下方构成支撑'}
    elif price < long_low * 0.998:
        long_relation = {'code': 'resistance', 'label': '长隧道在上方构成阻力'}
    else:
        long_relation = {'code': 'in_zone', 'label': '现价处于长隧道区间'}

    in_long_band = long_low * 0.998 <= price <= long_high * 1.002
    approaching_long = long_low > price and price >= long_low * 0.985
    in_fast = fast_low * 0.998 <= price <= fast_high * 1.002

    previous_low = _find_previous_low(bars, price)
    retest = _evaluate_retest(bars, price, previous_low)

    if has_long_tunnel and in_long_band:
        setup, label, action_label, tone = 'sell', '高抛区', '高抛关注', 'warning'
        strength = 78
        note = '价格进入长隧道阻力区，已有低吸仓位可参考高抛；不追高。'
    elif in_fast:
        setup, label, action_label, tone = 'buy', '低吸区', '低吸机会', 'success'
        strength = 76 + (6 if retest['status'] == 'confirmed' else 0) + (3 if ema8 >= ema13 else 0)
        note = '价格回踩 EMA8–EMA13 快隧道，可作为正T低吸参考；上方长隧道可作高抛目标。'
    elif retest['status'] == 'confirmed' and previous_low and price > previous_low['price']:
        setup, label, action_label, tone = 'buy', '回踩前低', '低吸机会', 'success'
        strength = 72 + (3 if ema8 >= ema13 else 0)
        note = '价格回踩前期低点后企稳，可作为低吸参考，等待快隧道进一步确认。'
    elif has_long_tunnel and approaching_long:
        setup, label, action_label, tone = 'sell_watch', '接近高抛区', '高抛关注', 'warning'
        strength = 62 + (3 if ema8 <= ema13 else 0)
        note = '价格接近上方长隧道阻力，关注冲高回落；若已有低吸仓位可参考高抛。'
    elif price < fast_low:
        if price >= fast_low * 0.99:
            setup, label, action_label, tone = 'watch', '接近低吸区', '等待观察', 'primary'
            strength = 52
            note = '价格略低于快隧道下沿，等待收回快隧道后再观察低吸。'
        else:
            setup, label, action_label, tone = 'watch', '等待收回', '等待观察', 'gray'
            strength = 40
            note = '价格位于快隧道下方，暂不逆势低吸，等待重新站回快隧道。'
    elif retest['status'] in ('testing', 'near'):
        setup, label, action_label, tone = 'watch', '回踩前低', '等待观察', 'primary'
        strength = 56 if retest['status'] == 'testing' else 50
        note = '价格靠近前期低点，观察能否缩量企稳；确认后再考虑低吸。'
    elif price > fast_high:
        near = price <= fast_high * 1.012
        setup, label, action_label, tone = 'watch', '等待回落', '等待观察', 'primary' if near else 'gray'
        strength = 50 if near else 38
        note = '价格位于快隧道上方，等待回踩快隧道形成低吸区间。'
    else:
        setup, label, action_label, tone = 'watch', '区间等待', '等待观察', 'gray'
        strength = 35
        note = '价格位于快隧道与长隧道之间，等待回到参考区间。'

    if setup == 'buy' and long_relation['code'] == 'resistance':
        overhead_pct = (long_low / price - 1) * 100 if price > 0 else 0
        if overhead_pct >= 1.5:
            strength += 3
        elif overhead_pct < 0.8:
            strength -= 4
    score = max(0, min(96, int(round(strength))))

    reasons = [note]
    if long_relation['code'] == 'resistance':
        reasons.append(f'长隧道 {long_low:.2f}–{long_high:.2f} 位于现价上方，构成高抛阻力区')
    elif long_relation['code'] == 'support':
        reasons.append(f'长隧道 {long_low:.2f}–{long_high:.2f} 位于现价下方，构成支撑')
    else:
        reasons.append(f'现价处于长隧道 {long_low:.2f}–{long_high:.2f} 区间内')
    if previous_low and retest['status'] != 'none':
        reasons.append(
            f"前期低点 {previous_low['price']:.2f}（{retest['label']}，距现价 {previous_low['distance_pct']:+.2f}%）"
        )
    if not has_long_tunnel:
        reasons.append('长隧道样本不足，暂不作为高抛依据')
    if ema8 > ema13:
        reasons.append('EMA8 位于 EMA13 上方，快隧道向上')
    elif ema8 < ema13:
        reasons.append('EMA8 位于 EMA13 下方，快隧道向下')

    previous_low_payload = None
    if previous_low:
        previous_low_payload = {
            **previous_low,
            'retest_status': retest['status'],
            'retest_label': retest['label'],
            'retest_tone': retest['tone'],
        }

    signal = {
        'setup': setup,
        'label': label,
        'action_label': action_label,
        'tone': tone,
        'score': score,
        'note': note,
    }

    return {
        'timeframe': timeframe,
        'timeframe_label': TIMEFRAMES[timeframe]['label'],
        'available': True,
        'has_long_tunnel': has_long_tunnel,
        'price': _round(price, 2),
        'change': _round(change, 2),
        'change_pct': _round(change_pct, 2),
        'ema': {
            'ema8': _round(ema8, 3),
            'ema13': _round(ema13, 3),
            'ema144': _round(ema144, 3),
            'ema166': _round(ema166, 3),
        },
        'fast_tunnel': {'low': _round(fast_low, 2), 'high': _round(fast_high, 2)},
        'long_tunnel': {'low': _round(long_low, 2), 'high': _round(long_high, 2)},
        'long_relation': long_relation,
        'previous_low': previous_low_payload,
        'signal': signal,
        'reasons': reasons,
        'chart_bars': _chart_bars(bars, series),
        'bars_count': len(bars),
        'latest_bar_time': bars[-1]['time'],
    }


def _compact_timeframe(analysis: dict | None, timeframe: str, error: str | None = None) -> dict:
    if not analysis:
        return {
            'timeframe': timeframe,
            'timeframe_label': TIMEFRAMES[timeframe]['label'],
            'available': False,
            'error': error or '数据暂不可用',
            'signal': {
                'setup': 'watch',
                'label': '数据暂缺',
                'action_label': '等待观察',
                'tone': 'gray',
                'score': 0,
                'note': error or '该周期分时数据暂时不可用。',
            },
        }
    return {
        'timeframe': timeframe,
        'timeframe_label': analysis['timeframe_label'],
        'available': True,
        'price': analysis['price'],
        'change_pct': analysis['change_pct'],
        'signal': analysis['signal'],
        'fast_tunnel': analysis['fast_tunnel'],
        'long_tunnel': analysis['long_tunnel'],
        'long_relation': analysis['long_relation'],
        'previous_low': analysis['previous_low'],
        'reasons': analysis['reasons'][:3],
        'latest_bar_time': analysis['latest_bar_time'],
    }


def _holding_view(stock, price: float | None, change_pct: float | None) -> dict:
    cost = float(stock.cost_price)
    current = float(price) if price and price > 0 else cost
    profit_pct = (current - cost) / cost * 100 if cost > 0 else None
    return {
        'code': try_normalize_stock_code(stock.code) or stock.code,
        'name': stock.name,
        'cost_price': _round(cost, 2),
        'shares': int(stock.shares),
        'current_price': _round(current, 2),
        'change_pct': _round(change_pct, 2),
        'profit_pct': _round(profit_pct, 2),
        'market_value': _round(current * int(stock.shares), 2),
    }


class TTradeService:
    @classmethod
    async def get_overview(cls, refresh: bool = False) -> dict:
        now = time.monotonic()
        if not refresh and _overview_cache.get('data') is not None and _overview_cache['expiry'] > now:
            return _overview_cache['data']

        holdings = await StockRepository.get_all()
        if not holdings:
            data = {
                'strategy': STRATEGY_INFO,
                'holdings': [],
                'summary': {'total': 0, 'buy_count': 0, 'sell_count': 0, 'watch_count': 0},
            }
            _overview_cache.update({'expiry': time.monotonic() + _CACHE_SECONDS, 'data': data})
            return data

        codes = [stock.code for stock in holdings]

        async def load_quotes():
            try:
                return await market_data.get_quotes(codes, force_refresh=refresh)
            except Exception as exc:
                logger.warning('做T概览批量行情获取失败: %s', str(exc)[:120])
                return {}

        semaphore = asyncio.Semaphore(8)

        async def inspect(stock):
            symbol = try_normalize_stock_code(stock.code)
            async with semaphore:
                try:
                    payload = await market_data.get_intraday(symbol, '5m', force_refresh=refresh)
                    analysis = analyze_bars(payload['bars'], '5m', payload.get('quote'))
                    return stock, symbol, analysis, payload.get('quote'), None
                except Exception as exc:
                    logger.warning('做T概览分析 %s 失败: %s', symbol, str(exc)[:120])
                    return stock, symbol, None, None, '分时行情暂时不可用'

        quotes, *inspected = await asyncio.gather(
            load_quotes(),
            *(inspect(stock) for stock in holdings),
        )
        items = []
        for stock, symbol, analysis, intraday_quote, error in inspected:
            quote = quotes.get(symbol) or intraday_quote or {}
            price = quote.get('price') or (analysis['price'] if analysis else None)
            change_pct = quote.get('change_pct')
            if change_pct is None and analysis:
                change_pct = analysis['change_pct']
            base = _holding_view(stock, price, change_pct)
            if analysis:
                item = {
                    **base,
                    'data_available': True,
                    'timeframe': '5m',
                    'timeframe_label': TIMEFRAMES['5m']['label'],
                    'signal': analysis['signal'],
                    'fast_tunnel': analysis['fast_tunnel'],
                    'long_tunnel': analysis['long_tunnel'],
                    'long_relation': analysis['long_relation'],
                    'previous_low': analysis['previous_low'],
                    'latest_bar_time': analysis['latest_bar_time'],
                }
            else:
                item = {
                    **base,
                    'data_available': False,
                    'timeframe': '5m',
                    'timeframe_label': TIMEFRAMES['5m']['label'],
                    'signal': {
                        'setup': 'watch',
                        'label': '数据暂缺',
                        'action_label': '等待观察',
                        'tone': 'gray',
                        'score': 0,
                        'note': error or '分时行情暂时不可用',
                    },
                    'fast_tunnel': None,
                    'long_tunnel': None,
                    'long_relation': None,
                    'previous_low': None,
                    'latest_bar_time': None,
                }
            items.append(item)

        priority = {'buy': 0, 'sell': 1, 'sell_watch': 2, 'watch': 3}
        items.sort(
            key=lambda item: (
                priority.get(item['signal']['setup'], 4),
                -item['signal']['score'],
                item['code'],
            )
        )

        summary = {
            'total': len(items),
            'buy_count': sum(1 for item in items if item['signal']['setup'] == 'buy'),
            'sell_count': sum(1 for item in items if item['signal']['setup'] in ('sell', 'sell_watch')),
            'watch_count': sum(1 for item in items if item['signal']['setup'] == 'watch'),
        }
        data = {'strategy': STRATEGY_INFO, 'holdings': items, 'summary': summary}
        _overview_cache.update({'expiry': time.monotonic() + _CACHE_SECONDS, 'data': data})
        return data

    @classmethod
    async def _build_detail_bundle(cls, holdings, symbol: str, refresh: bool) -> dict:
        stock = next(
            (item for item in holdings if try_normalize_stock_code(item.code) == symbol),
            None,
        )
        if stock is None:
            raise ValueError('该股票不在当前持仓中')

        semaphore = asyncio.Semaphore(4)

        async def load(timeframe):
            async with semaphore:
                return await market_data.get_intraday(symbol, timeframe, force_refresh=refresh)

        results = await asyncio.gather(
            *(load(timeframe) for timeframe in TIMEFRAME_ORDER),
            return_exceptions=True,
        )
        analyses = {}
        errors = {}
        quote = None
        fetched_times = []
        for timeframe, result in zip(TIMEFRAME_ORDER, results):
            if isinstance(result, Exception):
                errors[timeframe] = '分时行情暂时不可用'
                continue
            try:
                analysis = analyze_bars(result['bars'], timeframe, result.get('quote'))
                analyses[timeframe] = analysis
                if result.get('quote') and result['quote'].get('price'):
                    quote = result['quote']
                if result.get('fetched_at'):
                    fetched_times.append(result['fetched_at'])
            except Exception as exc:
                logger.warning('做T分析 %s %s 失败: %s', symbol, timeframe, type(exc).__name__)
                errors[timeframe] = '分时数据解析失败'
        if not analyses:
            raise RuntimeError('分时行情暂时不可用，请稍后重试')

        if quote is None:
            try:
                quotes = await market_data.get_quotes([symbol], force_refresh=refresh)
                quote = quotes.get(symbol)
            except Exception as exc:
                logger.warning('做T详情行情获取失败: %s', str(exc)[:120])

        price = quote.get('price') if quote else None
        change_pct = quote.get('change_pct') if quote else None
        if not price:
            first_analysis = next(iter(analyses.values()))
            price = first_analysis['price']
            change_pct = first_analysis['change_pct']
        holding = _holding_view(stock, price, change_pct)
        timeframes = [
            _compact_timeframe(analyses.get(timeframe), timeframe, errors.get(timeframe))
            for timeframe in TIMEFRAME_ORDER
        ]
        return {
            'holding': holding,
            'analyses': analyses,
            'timeframes': timeframes,
            'errors': errors,
            'data_time': max(fetched_times) if fetched_times else None,
        }

    @staticmethod
    def _build_overall(bundle: dict) -> dict:
        timeframes = bundle['timeframes']
        buy_candidates = [
            (index, item)
            for index, item in enumerate(timeframes)
            if item['available'] and item['signal']['setup'] == 'buy'
        ]
        sell_candidates = [
            (index, item)
            for index, item in enumerate(timeframes)
            if item['available'] and item['signal']['setup'] in ('sell', 'sell_watch')
        ]
        if buy_candidates:
            _, chosen = max(buy_candidates, key=lambda pair: (pair[1]['signal']['score'], -pair[0]))
            return {
                'action_label': '低吸机会',
                'tone': 'success',
                'timeframe': chosen['timeframe'],
                'timeframe_label': chosen['timeframe_label'],
                'signal_label': chosen['signal']['label'],
                'score': chosen['signal']['score'],
                'note': f"{chosen['timeframe_label']}出现{chosen['signal']['label']}，可重点观察快隧道的正T低吸参考。",
            }
        if sell_candidates:
            _, chosen = max(sell_candidates, key=lambda pair: (pair[1]['signal']['score'], -pair[0]))
            return {
                'action_label': '高抛关注',
                'tone': 'warning',
                'timeframe': chosen['timeframe'],
                'timeframe_label': chosen['timeframe_label'],
                'signal_label': chosen['signal']['label'],
                'score': chosen['signal']['score'],
                'note': f"{chosen['timeframe_label']}接近或进入长隧道阻力区，已有低吸仓位可参考高抛。",
            }
        available = [item for item in timeframes if item['available']]
        if available:
            chosen = max(available, key=lambda item: item['signal']['score'])
            return {
                'action_label': '等待观察',
                'tone': 'gray',
                'timeframe': chosen['timeframe'],
                'timeframe_label': chosen['timeframe_label'],
                'signal_label': chosen['signal']['label'],
                'score': chosen['signal']['score'],
                'note': '当前周期尚未进入明确的低吸或高抛区间，继续观察隧道位置变化。',
            }
        return {
            'action_label': '等待观察',
            'tone': 'gray',
            'timeframe': '5m',
            'timeframe_label': TIMEFRAMES['5m']['label'],
            'signal_label': '数据暂缺',
            'score': 0,
            'note': '分时行情暂时不可用，请稍后查看。',
        }

    @staticmethod
    def _shape_detail(bundle: dict, timeframe: str) -> dict:
        analysis = bundle['analyses'].get(timeframe)
        if analysis is None:
            raise RuntimeError('所选周期分时行情暂时不可用')
        previous_low = analysis['previous_low']
        steps = []
        steps.append(
            f"低吸参考：{analysis['fast_tunnel']['low']:.2f}–{analysis['fast_tunnel']['high']:.2f}"
            f"（EMA8 / EMA13 快隧道）"
        )
        steps.append(
            f"高抛参考：{analysis['long_tunnel']['low']:.2f}–{analysis['long_tunnel']['high']:.2f}"
            f"（{analysis['long_relation']['label']}）"
        )
        if previous_low:
            steps.append(
                f"前期低点：{previous_low['price']:.2f}，当前{previous_low['retest_label']}"
            )
        else:
            steps.append('前期低点：当前周期暂未识别到有效的前低结构')
        return {
            'holding': bundle['holding'],
            'timeframe': timeframe,
            'timeframe_label': TIMEFRAMES[timeframe]['label'],
            'analysis': analysis,
            'timeframes': bundle['timeframes'],
            'overall': TTradeService._build_overall(bundle),
            'plan': {
                'buy_zone': analysis['fast_tunnel'],
                'sell_zone': analysis['long_tunnel'],
                'previous_low': previous_low,
                'steps': steps,
            },
            'data_time': bundle['data_time'],
            'errors': [
                {'timeframe': key, 'message': message}
                for key, message in bundle['errors'].items()
            ],
        }

    @classmethod
    async def get_detail(cls, code: str, timeframe: str = '5m', refresh: bool = False) -> dict:
        if timeframe not in TIMEFRAMES:
            raise ValueError('不支持的分时周期')
        try:
            symbol = try_normalize_stock_code(code)
        except ValueError as exc:
            raise ValueError('股票代码格式不正确') from exc
        if not symbol.startswith(('sh', 'sz', 'bj')):
            raise ValueError('股票代码格式不正确')

        now = time.monotonic()
        cached = _detail_cache.get(symbol)
        if not refresh and cached and cached[0] > now:
            bundle = cached[1]
        else:
            holdings = await StockRepository.get_all()
            bundle = await cls._build_detail_bundle(holdings, symbol, refresh)
            _detail_cache[symbol] = (time.monotonic() + _CACHE_SECONDS, bundle)
        return cls._shape_detail(bundle, timeframe)
