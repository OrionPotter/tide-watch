from __future__ import annotations

import asyncio
import math
import os
import time
from datetime import datetime

import requests

from utils.logger import get_logger
from utils.stock_code import try_normalize_stock_code

logger = get_logger('market_data')

TIMEFRAMES = {
    '5m': {'label': '5分钟', 'tencent': 'm5'},
    '15m': {'label': '15分钟', 'tencent': 'm15'},
    '30m': {'label': '30分钟', 'tencent': 'm30'},
    '1h': {'label': '1小时', 'tencent': 'm60'},
}

_INTRADAY_URL = 'https://ifzq.gtimg.cn/appstock/app/kline/mkline'
_DAILY_URLS = (
    'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get',
    'https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get',
)
_QUOTE_URL = 'https://qt.gtimg.cn/q='
_MARKET_RANK_URL = 'https://push2.eastmoney.com/api/qt/clist/get'
_SINA_RANK_URL = 'https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData'
_SINA_COUNT_URL = 'https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeStockCount'

_HEADERS = {'User-Agent': 'Mozilla/5.0'}

_quote_cache: dict[str, tuple[float, dict]] = {}
_intraday_cache: dict[tuple[str, str], tuple[float, dict]] = {}
_daily_cache: dict[str, tuple[float, list[dict]]] = {}
_market_rank_cache: dict[str, object] = {'expiry': 0.0, 'data': None, 'total': 0}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, '').strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if math.isfinite(value) and value > 0 else default


def reset_caches() -> None:
    _quote_cache.clear()
    _intraday_cache.clear()
    _daily_cache.clear()
    _market_rank_cache.update({'expiry': 0.0, 'data': None, 'total': 0})


def _number(value, default=None):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _symbol(code: str) -> str:
    normalized = try_normalize_stock_code(code)
    if not normalized or not normalized.startswith(('sh', 'sz', 'bj')):
        raise ValueError('无效股票代码')
    return normalized


def _parse_quote_fields(symbol: str, fields: list[str]) -> dict | None:
    if len(fields) < 38:
        return None
    price = _number(fields[3])
    if price is None or price <= 0:
        return None
    prev_close = _number(fields[4])
    open_price = _number(fields[5])
    high = _number(fields[33])
    low = _number(fields[34])
    change = _number(fields[31])
    change_pct = _number(fields[32])
    if change_pct is None and prev_close and prev_close > 0:
        change_pct = (price - prev_close) / prev_close * 100
    if change is None and prev_close:
        change = price - prev_close
    amount = _number(fields[37])
    raw_time = fields[30] if len(fields) > 30 else ''
    updated_at = None
    if raw_time:
        try:
            updated_at = datetime.strptime(raw_time[:14], '%Y%m%d%H%M%S').strftime('%Y-%m-%d %H:%M:%S')
        except ValueError:
            updated_at = raw_time
    return {
        'code': symbol,
        'name': fields[1] if len(fields) > 1 else '',
        'price': round(price, 3),
        'prev_close': round(prev_close, 3) if prev_close is not None else None,
        'open': round(open_price, 3) if open_price is not None else None,
        'high': round(high, 3) if high is not None else None,
        'low': round(low, 3) if low is not None else None,
        'change': round(change, 3) if change is not None else None,
        'change_pct': round(change_pct, 2) if change_pct is not None else None,
        'volume': _number(fields[6], 0) or 0,
        'amount': amount * 10000 if amount is not None else None,
        'turnover': _number(fields[38]),
        'updated_at': updated_at,
    }


def parse_tencent_quote_text(text: str) -> dict[str, dict]:
    quotes = {}
    for line in (text or '').splitlines():
        key, sep, payload = line.strip().partition('=')
        if not sep or not key.startswith('v_'):
            continue
        symbol = key[2:].strip().lower()
        if len(symbol) != 8 or symbol[:2] not in {'sh', 'sz', 'bj'} or not symbol[2:].isdigit():
            continue
        fields = payload.strip().strip(';').strip('"').split('~')
        quote = _parse_quote_fields(symbol, fields)
        if quote:
            quotes[symbol] = quote
    return quotes


def _fallback_quote(code: str, price: float) -> dict:
    return {
        'code': code,
        'name': '',
        'price': round(float(price), 3),
        'prev_close': None,
        'open': None,
        'high': None,
        'low': None,
        'change': None,
        'change_pct': None,
        'volume': 0,
        'amount': None,
        'turnover': None,
        'updated_at': None,
    }


async def get_quotes(codes, *, force_refresh: bool = False) -> dict[str, dict]:
    requested = []
    for code in codes or []:
        try:
            symbol = _symbol(code)
        except ValueError:
            continue
        if symbol not in requested:
            requested.append(symbol)
    if not requested:
        return {}

    now = time.monotonic()
    ttl = _env_float('QUOTE_BATCH_CACHE_TTL_SECONDS', 3)
    quotes = {}
    pending = []
    for symbol in requested:
        cached = _quote_cache.get(symbol)
        if not force_refresh and cached and cached[0] > now:
            quotes[symbol] = cached[1]
        else:
            pending.append(symbol)

    if pending:
        semaphore = asyncio.Semaphore(8)
        chunks = [pending[index:index + 60] for index in range(0, len(pending), 60)]

        async def fetch_chunk(chunk):
            async with semaphore:
                def request():
                    response = requests.get(
                        _QUOTE_URL + ','.join(chunk),
                        timeout=_env_float('QUOTE_HTTP_TIMEOUT_SECONDS', 5),
                        headers=_HEADERS,
                    )
                    response.raise_for_status()
                    return response.text

                text = await asyncio.to_thread(request)
                return parse_tencent_quote_text(text)

        results = await asyncio.gather(*(fetch_chunk(chunk) for chunk in chunks), return_exceptions=True)
        fetched = {}
        for item in results:
            if isinstance(item, Exception):
                logger.warning('腾讯批量行情解析失败: %s', str(item)[:120])
                continue
            fetched.update(item)

        missing = [symbol for symbol in pending if symbol not in fetched]
        if missing:
            try:
                from services.portfolio_service import PortfolioService
                prices = await PortfolioService.get_batch_prices(missing, force_refresh=force_refresh)
                for symbol in missing:
                    price = prices.get(symbol)
                    if price is not None and math.isfinite(price) and price > 0:
                        fetched[symbol] = _fallback_quote(symbol, price)
            except Exception as exc:
                logger.warning('批量行情回退失败: %s', str(exc)[:120])

        expiry = time.monotonic() + ttl
        for symbol in pending:
            quote = fetched.get(symbol)
            if quote:
                _quote_cache[symbol] = (expiry, quote)
                quotes[symbol] = quote
    return quotes


def _parse_intraday_time(raw: str) -> str:
    value = str(raw).strip()
    if len(value) >= 12 and value[:12].isdigit():
        return datetime.strptime(value[:12], '%Y%m%d%H%M').strftime('%Y-%m-%d %H:%M')
    raise ValueError('分时 K 线时间格式异常')


def parse_intraday_payload(payload: dict, symbol: str, timeframe: str) -> dict:
    if timeframe not in TIMEFRAMES:
        raise ValueError('不支持的分时周期')
    config = TIMEFRAMES[timeframe]
    data_root = payload.get('data') if isinstance(payload, dict) else None
    data = data_root.get(symbol) if isinstance(data_root, dict) else None
    if not isinstance(data, dict):
        raise ValueError('分时行情响应为空')

    raw_bars = data.get(config['tencent']) or []
    bars_by_time = {}
    for raw in raw_bars:
        if not isinstance(raw, (list, tuple)) or len(raw) < 6:
            continue
        try:
            time_label = _parse_intraday_time(raw[0])
            open_price = float(raw[1])
            close_price = float(raw[2])
            high = float(raw[3])
            low = float(raw[4])
            volume = float(raw[5])
        except (TypeError, ValueError):
            continue
        values = (open_price, close_price, high, low, volume)
        if not all(math.isfinite(value) for value in values):
            continue
        if min(open_price, close_price, high, low) <= 0 or volume < 0:
            continue
        if low > min(open_price, close_price) or max(open_price, close_price) > high:
            continue
        bars_by_time[time_label] = {
            'time': time_label,
            'open': round(open_price, 3),
            'high': round(high, 3),
            'low': round(low, 3),
            'close': round(close_price, 3),
            'volume': round(volume, 2),
        }
    if not bars_by_time:
        raise ValueError('分时 K 线为空')
    bars = [bars_by_time[key] for key in sorted(bars_by_time)]

    quote = None
    root_quotes = data.get('qt')
    if isinstance(root_quotes, dict):
        fields = root_quotes.get(symbol)
        if isinstance(fields, (list, tuple)):
            quote = _parse_quote_fields(symbol, [str(item) for item in fields])
    if quote is None:
        previous_close = _number(data.get('prec'))
        last = bars[-1]
        if previous_close is None and len(bars) > 1:
            previous_close = bars[-2]['close']
        change = last['close'] - previous_close if previous_close else None
        change_pct = change / previous_close * 100 if previous_close and change is not None else None
        quote = {
            'code': symbol,
            'name': '',
            'price': last['close'],
            'prev_close': previous_close,
            'open': bars[0]['open'],
            'high': max(bar['high'] for bar in bars),
            'low': min(bar['low'] for bar in bars),
            'change': round(change, 3) if change is not None else None,
            'change_pct': round(change_pct, 2) if change_pct is not None else None,
            'volume': sum(bar['volume'] for bar in bars),
            'amount': None,
            'turnover': None,
            'updated_at': bars[-1]['time'],
        }

    return {
        'code': symbol,
        'timeframe': timeframe,
        'label': config['label'],
        'bars': bars,
        'quote': quote,
        'source': 'tencent',
        'fetched_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    }


async def get_intraday(code: str, timeframe: str = '5m', *, force_refresh: bool = False) -> dict:
    symbol = _symbol(code)
    if timeframe not in TIMEFRAMES:
        raise ValueError('不支持的分时周期')
    key = (symbol, timeframe)
    now = time.monotonic()
    cached = _intraday_cache.get(key)
    if not force_refresh and cached and cached[0] > now:
        return cached[1]

    config = TIMEFRAMES[timeframe]

    def request():
        response = requests.get(
            _INTRADAY_URL,
            params={'param': f'{symbol},{config["tencent"]},,640'},
            timeout=_env_float('INTRADAY_HTTP_TIMEOUT_SECONDS', 8),
            headers=_HEADERS,
        )
        response.raise_for_status()
        return response.json()

    try:
        payload = await asyncio.to_thread(request)
        result = parse_intraday_payload(payload, symbol, timeframe)
    except Exception as exc:
        logger.warning('分时行情 %s %s 获取失败: %s', symbol, timeframe, str(exc)[:120])
        raise RuntimeError('分时行情暂时不可用') from exc

    expiry = time.monotonic() + _env_float('INTRADAY_CACHE_TTL_SECONDS', 25)
    _intraday_cache[key] = (expiry, result)
    if result.get('quote'):
        _quote_cache[symbol] = (time.monotonic() + _env_float('QUOTE_BATCH_CACHE_TTL_SECONDS', 3), result['quote'])
    return result


def parse_daily_payload(payload: dict, symbol: str) -> list[dict]:
    data_root = payload.get('data') if isinstance(payload, dict) else None
    data = data_root.get(symbol) if isinstance(data_root, dict) else None
    if not isinstance(data, dict):
        raise ValueError('日线行情响应为空')
    rows = data.get('qfqday') or data.get('day') or []
    bars = []
    for raw in rows:
        if not isinstance(raw, (list, tuple)) or len(raw) < 6:
            continue
        try:
            day = str(raw[0]).strip()[:10]
            open_price = float(raw[1])
            close_price = float(raw[2])
            high = float(raw[3])
            low = float(raw[4])
            volume = float(raw[5])
        except (TypeError, ValueError):
            continue
        if not day:
            continue
        values = (open_price, close_price, high, low, volume)
        if not all(math.isfinite(value) for value in values):
            continue
        if min(open_price, close_price, high, low) <= 0 or volume < 0:
            continue
        if low > min(open_price, close_price) or max(open_price, close_price) > high:
            continue
        bars.append({
            'date': day,
            'open': round(open_price, 3),
            'high': round(high, 3),
            'low': round(low, 3),
            'close': round(close_price, 3),
            'volume': round(volume, 2),
        })
    bars.sort(key=lambda item: item['date'])
    if not bars:
        raise ValueError('日线 K 线为空')
    return bars


async def get_daily_bars(code: str, count: int = 160, *, force_refresh: bool = False) -> list[dict]:
    symbol = _symbol(code)
    now = time.monotonic()
    cached = _daily_cache.get(symbol)
    if not force_refresh and cached and cached[0] > now:
        return cached[1]

    def request():
        last_error = None
        for url in _DAILY_URLS:
            try:
                response = requests.get(
                    url,
                    params={'param': f'{symbol},day,,,{int(count)},qfq'},
                    timeout=_env_float('DAILY_HTTP_TIMEOUT_SECONDS', 8),
                    headers={**_HEADERS, 'Referer': 'https://gu.qq.com/'},
                )
                response.raise_for_status()
                return parse_daily_payload(response.json(), symbol)
            except Exception as exc:
                last_error = exc
                logger.warning('腾讯日线 %s 源 %s 失败: %s', symbol, url.split('/')[2], str(exc)[:100])
        raise RuntimeError('日线行情暂时不可用') from last_error

    try:
        bars = await asyncio.to_thread(request)
    except Exception as exc:
        raise RuntimeError('日线行情暂时不可用') from exc

    if len(bars) > count:
        bars = bars[-count:]
    expiry = time.monotonic() + _env_float('DAILY_BAR_CACHE_SECONDS', 1800)
    _daily_cache[symbol] = (expiry, bars)
    return bars


def _clean_rank_item(raw_code: str, name: str, price, change_pct, amount, turnover=None, volume_ratio=None):
    raw_code = str(raw_code or '').strip()
    name = str(name or '').strip()
    if len(raw_code) != 6 or not raw_code.isdigit() or not name:
        return None
    if any(token in name.upper() for token in ('ST', '退')):
        return None
    price = _number(price)
    amount = _number(amount)
    if price is None or price <= 0 or amount is None or amount <= 0:
        return None
    symbol = try_normalize_stock_code(raw_code)
    if not symbol.startswith(('sh', 'sz')):
        return None
    return {
        'code': symbol,
        'name': name,
        'price': round(price, 2),
        'change_pct': _number(change_pct),
        'amount': amount,
        'turnover': _number(turnover),
        'volume_ratio': _number(volume_ratio),
    }


def _request_eastmoney_rank(limit: int) -> list[dict]:
    params = {
        'pn': 1,
        'pz': max(limit * 2, 100),
        'po': 1,
        'np': 1,
        'fltt': 2,
        'invt': 2,
        'fid': 'f6',
        'fs': 'm:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048',
        'fields': 'f12,f14,f2,f3,f6,f8,f10',
    }
    response = requests.get(
        _MARKET_RANK_URL,
        params=params,
        timeout=_env_float('MARKET_RANK_HTTP_TIMEOUT_SECONDS', 8),
        headers={**_HEADERS, 'Referer': 'https://quote.eastmoney.com/'},
    )
    response.raise_for_status()
    payload = response.json()
    rows = payload.get('data', {}).get('diff') or []
    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = _clean_rank_item(
            row.get('f12'), row.get('f14'), row.get('f2'), row.get('f3'),
            row.get('f6'), row.get('f8'), row.get('f10'),
        )
        if item:
            items.append(item)
    total = payload.get('data', {}).get('total') or len(items)
    return items, total


def _request_sina_rank(limit: int):
    headers = {**_HEADERS, 'Referer': 'https://finance.sina.com.cn/'}
    timeout = _env_float('MARKET_RANK_HTTP_TIMEOUT_SECONDS', 8)
    response = requests.get(
        _SINA_RANK_URL,
        params={
            'page': 1,
            'num': max(limit * 2, 100),
            'sort': 'amount',
            'asc': 0,
            'node': 'hs_a',
            'symbol': '',
            '_s_r_a': 'page',
        },
        timeout=timeout,
        headers=headers,
    )
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list):
        rows = []
    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = _clean_rank_item(
            row.get('code') or row.get('symbol'), row.get('name'), row.get('trade'),
            row.get('changepercent'), row.get('amount'), row.get('turnoverratio'),
        )
        if item:
            items.append(item)
    total = len(items)
    try:
        count_response = requests.get(
            _SINA_COUNT_URL,
            params={'node': 'hs_a'},
            timeout=timeout,
            headers=headers,
        )
        count_response.raise_for_status()
        total = int(str(count_response.text).strip().strip('"')) or total
    except Exception:
        pass
    return items, total


def _request_market_rank(limit: int) -> tuple[list[dict], int]:
    errors = []
    for name, fetcher in (('sina', _request_sina_rank), ('eastmoney', _request_eastmoney_rank)):
        try:
            items, total = fetcher(limit)
        except Exception as exc:
            errors.append(f'{name}: {type(exc).__name__}')
            continue
        if items:
            return items, total
        errors.append(f'{name}: empty')
    raise RuntimeError('全市场活跃列表暂时不可用: ' + ', '.join(errors))


async def get_market_ranked_symbols(limit: int = 60, *, force_refresh: bool = False) -> dict:
    now = time.monotonic()
    if not force_refresh and _market_rank_cache.get('data') is not None and _market_rank_cache['expiry'] > now:
        data = _market_rank_cache['data']
        return {'items': data[:limit], 'total': _market_rank_cache.get('total', len(data))}

    try:
        items, total = await asyncio.to_thread(_request_market_rank, limit)
    except Exception as exc:
        logger.warning('全市场活跃列表获取失败: %s', str(exc)[:160])
        raise RuntimeError('全市场活跃列表暂时不可用') from exc
    items.sort(key=lambda item: item['amount'], reverse=True)
    if not items:
        raise RuntimeError('全市场活跃列表暂时不可用')
    total = total or len(items)

    expiry = time.monotonic() + _env_float('MARKET_RANK_CACHE_SECONDS', 300)
    _market_rank_cache.update({'expiry': expiry, 'data': items, 'total': total})
    return {'items': items[:limit], 'total': total}
