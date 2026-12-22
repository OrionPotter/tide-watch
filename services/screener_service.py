from __future__ import annotations

import asyncio
import math
import time

from repositories.kline_repository import KlineRepository
from repositories.monitor_repository import MonitorStockRepository
from repositories.portfolio_repository import StockRepository
from services import market_data
from utils.indicators import macd_series, sma_series
from utils.logger import get_logger
from utils.stock_code import try_normalize_stock_code

logger = get_logger('screener_service')

STRATEGIES = {
    'macd': {
        'label': 'MACD 策略',
        'tagline': '捕捉动能拐点与趋势延续',
        'description': '使用标准 MACD(12, 26, 9) 计算 DIF、DEA 与红绿柱，结合量比和 20 日均线确认信号质量。',
        'default_mode': 'golden_cross',
        'modes': {
            'golden_cross': {
                'label': '金叉启动',
                'description': 'DIF 在近 3 个交易日内上穿 DEA，红柱转强，并叠加量能与均线确认。',
            },
            'bullish': {
                'label': '多头延续',
                'description': 'DIF、DEA 均位于零轴上方，红柱继续放大，收盘价站稳 20 日均线。',
            },
        },
    },
    'volume_price': {
        'label': '量价关系',
        'tagline': '从量能与价格结构寻找确认',
        'description': '比较最新成交量与近 5 日均量，结合 20 日高点位置、均线结构和 K 线形态，筛选放量突破或缩量回踩。',
        'default_mode': 'breakout',
        'modes': {
            'breakout': {
                'label': '放量突破',
                'description': '量比明显放大，收盘站上 20 日均线，并逼近或突破近 20 日高点，寻找量价齐升。',
            },
            'pullback': {
                'label': '缩量回踩',
                'description': '价格自 20 日高点温和回撤，成交量收缩至 5 日均量下方，同时守住 20 日均线。',
            },
        },
    },
}

POOLS = {
    'watchlist': '持仓 + 监控',
    'market': '全市场活跃',
}

_CACHE_SECONDS = 60.0
_MARKET_SAMPLE_SIZE = 60
_result_cache: dict[tuple[str, str, str], tuple[float, dict]] = {}


def reset_caches() -> None:
    _result_cache.clear()


def _round(value, digits=2):
    if value is None:
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return round(number, digits)


def _frame_to_bars(frame) -> list[dict]:
    if frame is None or getattr(frame, 'empty', True):
        return []
    bars = []
    for row in frame.to_dict('records'):
        raw_date = row.get('日期', row.get('date'))
        if raw_date is None:
            continue
        try:
            day = raw_date.strftime('%Y-%m-%d') if hasattr(raw_date, 'strftime') else str(raw_date)[:10]
            open_price = float(row.get('开盘', row.get('open')))
            close_price = float(row.get('收盘', row.get('close')))
            high = float(row.get('最高', row.get('high')))
            low = float(row.get('最低', row.get('low')))
            volume = float(row.get('volume', row.get('成交量', 0)) or 0)
        except (TypeError, ValueError):
            continue
        values = (open_price, close_price, high, low, volume)
        if not all(math.isfinite(value) for value in values):
            continue
        if min(open_price, close_price, high, low) <= 0 or volume < 0:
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
    return bars


def _prepare(bars: list[dict]):
    if not bars:
        return None
    closes = [float(bar['close']) for bar in bars]
    opens = [float(bar['open']) for bar in bars]
    highs = [float(bar['high']) for bar in bars]
    lows = [float(bar['low']) for bar in bars]
    volumes = [float(bar['volume']) for bar in bars]
    return closes, opens, highs, lows, volumes


def _volume_ratio(volumes):
    if len(volumes) < 6 or volumes[-1] <= 0:
        return None
    baseline = sum(volumes[-6:-1]) / 5
    if baseline <= 0:
        return None
    return volumes[-1] / baseline


def _base_result(code, name, bars, closes, strategy, mode, mode_label, score, reasons, chips, metrics):
    change_pct = (closes[-1] / closes[-2] - 1) * 100 if len(closes) > 1 and closes[-2] > 0 else 0.0
    return {
        'code': code,
        'name': name,
        'close': _round(closes[-1], 2),
        'change_pct': _round(change_pct, 2),
        'score': int(max(0, min(98, round(score)))),
        'signal_label': mode_label,
        'strategy': strategy,
        'mode': mode,
        'reasons': reasons,
        'metric_chips': chips,
        'metrics': metrics,
        'sparkline': [_round(value, 2) for value in closes[-30:]],
        'data_date': bars[-1]['date'],
    }


def evaluate_macd(code: str, name: str, bars: list[dict], mode: str):
    prepared = _prepare(bars)
    if prepared is None or len(prepared[0]) < 40:
        return None
    closes, opens, highs, lows, volumes = prepared
    dif, dea, hist = macd_series(closes, 12, 26, 9)
    ma20_series = sma_series(closes, 20)
    ma20 = ma20_series[-1]
    volume_ratio = _volume_ratio(volumes)
    if ma20 is None or volume_ratio is None:
        return None
    mode_label = STRATEGIES['macd']['modes'][mode]['label']

    if mode == 'golden_cross':
        cross_index = None
        for index in range(max(1, len(closes) - 3), len(closes)):
            if dif[index - 1] <= dea[index - 1] and dif[index] > dea[index]:
                cross_index = index
                break
        if cross_index is None or dif[-1] <= dea[-1] or hist[-1] <= 0:
            return None
        if cross_index < len(closes) - 1 and hist[-1] < hist[-2] * 0.95:
            return None
        days_ago = len(closes) - 1 - cross_index
        score = 54
        score += {0: 18, 1: 13, 2: 8, 3: 4}.get(days_ago, 0)
        if dif[-1] > 0:
            score += 10
        else:
            score -= 4
        if dea[-1] > 0:
            score += 5
        if hist[-1] > hist[-2]:
            score += 8
        if volume_ratio >= 1.5:
            score += 8
        elif volume_ratio >= 1.1:
            score += 4
        if closes[-1] > ma20:
            score += 8
        if len(closes) > 6 and closes[-1] > closes[-6]:
            score += 4
        cross_text = '今日' if days_ago == 0 else f'{days_ago}日前'
        reasons = [f'DIF 于{cross_text}上穿 DEA，形成 MACD 金叉']
        if dif[-1] > 0 and dea[-1] > 0:
            reasons.append('DIF、DEA 位于零轴上方，趋势动能偏强')
        elif dif[-1] > 0:
            reasons.append('DIF 已回到零轴上方，DEA 仍在修复')
        else:
            reasons.append('DIF、DEA 仍在零轴下方，属于左侧反弹信号')
        if hist[-1] > hist[-2]:
            reasons.append(f'MACD 红柱 {hist[-1]:.3f}，较前一日放大')
        if volume_ratio >= 1.1:
            reasons.append(f'量比 {volume_ratio:.2f}，量能配合')
        if closes[-1] > ma20:
            reasons.append('收盘价站上 20 日均线')
        chips = [
            {'label': 'DIF', 'value': f'{dif[-1]:.3f}'},
            {'label': 'DEA', 'value': f'{dea[-1]:.3f}'},
            {'label': '红柱', 'value': f'{hist[-1]:+.3f}'},
            {'label': '量比', 'value': f'{volume_ratio:.2f}'},
        ]
        metrics = {
            'dif': _round(dif[-1], 3),
            'dea': _round(dea[-1], 3),
            'hist': _round(hist[-1], 3),
            'volume_ratio': _round(volume_ratio, 2),
            'ma20': _round(ma20, 2),
            'cross_days_ago': days_ago,
        }
    else:
        if not (dif[-1] > dea[-1] and dif[-1] > 0 and dea[-1] > 0 and hist[-1] > 0):
            return None
        if not (hist[-1] > hist[-2] and closes[-1] > ma20):
            return None
        score = 60
        if dea[-1] > 0:
            score += 8
        hist_prev = abs(hist[-2]) if hist[-2] else 0
        if hist_prev > 0 and hist[-1] / hist_prev >= 1.1:
            score += 8
        else:
            score += 5
        if volume_ratio >= 1.5:
            score += 7
        elif volume_ratio >= 1.1:
            score += 3
        score += 8
        if len(ma20_series) > 6 and ma20_series[-6] is not None and ma20 > ma20_series[-6]:
            score += 6
        reasons = [
            'DIF、DEA 位于零轴上方，MACD 处于多头区间',
            'DIF 位于 DEA 上方，红柱继续放大',
            '收盘价站稳 20 日均线',
        ]
        if volume_ratio >= 1.1:
            reasons.append(f'量比 {volume_ratio:.2f}，量能配合')
        if len(ma20_series) > 6 and ma20_series[-6] is not None and ma20 > ma20_series[-6]:
            reasons.append('20 日均线保持上行')
        chips = [
            {'label': 'DIF', 'value': f'{dif[-1]:.3f}'},
            {'label': 'DEA', 'value': f'{dea[-1]:.3f}'},
            {'label': '红柱', 'value': f'{hist[-1]:+.3f}'},
            {'label': '量比', 'value': f'{volume_ratio:.2f}'},
        ]
        metrics = {
            'dif': _round(dif[-1], 3),
            'dea': _round(dea[-1], 3),
            'hist': _round(hist[-1], 3),
            'volume_ratio': _round(volume_ratio, 2),
            'ma20': _round(ma20, 2),
        }
    return _base_result(code, name, bars, closes, 'macd', mode, mode_label, score, reasons[:4], chips, metrics)


def evaluate_volume_price(code: str, name: str, bars: list[dict], mode: str):
    prepared = _prepare(bars)
    if prepared is None or len(prepared[0]) < 30:
        return None
    closes, opens, highs, lows, volumes = prepared
    volume_ratio = _volume_ratio(volumes)
    if volume_ratio is None:
        return None
    ma5 = sum(closes[-5:]) / 5
    ma10 = sum(closes[-10:]) / 10
    ma20_series = sma_series(closes, 20)
    ma20 = ma20_series[-1]
    ma20_prev = ma20_series[-6] if len(ma20_series) >= 6 else None
    if ma20 is None:
        return None
    close = closes[-1]
    change_pct = (close / closes[-2] - 1) * 100 if closes[-2] > 0 else 0.0
    return_5d = (close / closes[-6] - 1) * 100 if len(closes) > 6 and closes[-6] > 0 else 0.0
    high20_prev = max(highs[-21:-1]) if len(highs) > 21 else max(highs[:-1])
    high20 = max(highs[-20:])
    drawdown = (close / high20 - 1) * 100 if high20 > 0 else 0.0
    distance_to_high = (close / high20_prev - 1) * 100 if high20_prev > 0 else 0.0
    mode_label = STRATEGIES['volume_price']['modes'][mode]['label']

    if mode == 'breakout':
        if not (
            volume_ratio >= 1.5
            and close > ma20
            and change_pct > 0
            and return_5d > 0
            and close >= high20_prev * 0.97
        ):
            return None
        score = 55
        if volume_ratio >= 2.5:
            score += 15
        elif volume_ratio >= 2.0:
            score += 12
        else:
            score += 8
        if close > high20_prev:
            score += 12
        elif close >= high20_prev * 0.99:
            score += 8
        else:
            score += 4
        if close > ma5 > ma10 > ma20:
            score += 7
        elif close > ma10:
            score += 4
        if 1 <= change_pct <= 9:
            score += 5
        if return_5d > 3:
            score += 5
        elif return_5d > 0:
            score += 2
        if close >= opens[-1]:
            score += 3
        reasons = []
        reasons.append(f'量比 {volume_ratio:.2f}，成交量较 5 日均量明显放大')
        if close > high20_prev:
            reasons.append('收盘价突破近 20 日高点，形成放量突破')
        else:
            reasons.append(f'收盘价逼近近 20 日高点（距高点 {distance_to_high:+.1f}%）')
        reasons.append('收盘价站上 20 日均线')
        if close > ma5 > ma10 > ma20:
            reasons.append('短中期均线呈多头排列')
        reasons.append(f'近 5 日累计上涨 {return_5d:.1f}%')
        chips = [
            {'label': '量比', 'value': f'{volume_ratio:.2f}'},
            {'label': '5日', 'value': f'{return_5d:+.1f}%'},
            {'label': '距20日高', 'value': f'{distance_to_high:+.1f}%'},
            {'label': '收盘/MA20', 'value': f'{(close / ma20 - 1) * 100:+.1f}%'},
        ]
        metrics = {
            'volume_ratio': _round(volume_ratio, 2),
            'return_5d': _round(return_5d, 2),
            'drawdown_from_high': _round(drawdown, 2),
            'distance_to_high': _round(distance_to_high, 2),
            'ma20': _round(ma20, 2),
            'change_pct': _round(change_pct, 2),
        }
    else:
        if not (
            close > ma20
            and -12 <= drawdown <= -1.5
            and volume_ratio <= 0.85
            and change_pct >= -3
        ):
            return None
        score = 55
        if volume_ratio <= 0.55:
            score += 15
        elif volume_ratio <= 0.7:
            score += 12
        else:
            score += 7
        if close >= ma10:
            score += 8
        if close >= ma5:
            score += 3
        if -8 <= drawdown <= -3:
            score += 8
        elif drawdown < -8:
            score += 3
        else:
            score += 5
        if ma20_prev is not None and ma20 > ma20_prev:
            score += 5
        if close >= opens[-1]:
            score += 4
        if change_pct > -1:
            score += 3
        reasons = [
            f'较近 20 日高点回撤 {abs(drawdown):.1f}%，处于回调区间',
            f'量比 {volume_ratio:.2f}，成交量较 5 日均量收缩',
        ]
        if close >= ma10:
            reasons.append('收盘价守住 10 日与 20 日均线')
        else:
            reasons.append('收盘价守住 20 日均线')
        if ma20_prev is not None and ma20 > ma20_prev:
            reasons.append('20 日均线保持上行，趋势未破坏')
        if close >= opens[-1]:
            reasons.append('最新 K 线收阳，出现企稳迹象')
        chips = [
            {'label': '量比', 'value': f'{volume_ratio:.2f}'},
            {'label': '回撤', 'value': f'{drawdown:.1f}%'},
            {'label': '5日', 'value': f'{return_5d:+.1f}%'},
            {'label': '收盘/MA20', 'value': f'{(close / ma20 - 1) * 100:+.1f}%'},
        ]
        metrics = {
            'volume_ratio': _round(volume_ratio, 2),
            'return_5d': _round(return_5d, 2),
            'drawdown_from_high': _round(drawdown, 2),
            'ma20': _round(ma20, 2),
            'change_pct': _round(change_pct, 2),
        }
    return _base_result(code, name, bars, closes, 'volume_price', mode, mode_label, score, reasons[:4], chips, metrics)


def evaluate_stock(strategy: str, mode: str, code: str, name: str, bars: list[dict]):
    if strategy == 'macd':
        return evaluate_macd(code, name, bars, mode)
    if strategy == 'volume_price':
        return evaluate_volume_price(code, name, bars, mode)
    raise ValueError('不支持的选股策略')


class ScreenerService:
    @staticmethod
    async def _load_watchlist_universe(refresh: bool = False):
        holdings, monitors = await asyncio.gather(
            StockRepository.get_all(),
            MonitorStockRepository.get_enabled(),
        )
        names = {}
        order = []
        for stock in holdings:
            symbol = try_normalize_stock_code(stock.code)
            if symbol not in names:
                names[symbol] = stock.name
                order.append(symbol)
        for stock in monitors:
            symbol = try_normalize_stock_code(stock.code)
            if symbol not in names:
                names[symbol] = stock.name
                order.append(symbol)
        if not order:
            return {'items': [], 'universe_size': 0, 'total_market': 0, 'note': '当前没有持仓或监控股票'}

        frames = await KlineRepository.get_batch_by_codes(order, limit=160)
        items = []
        missing = []
        bars_by_code = {}
        for symbol in order:
            bars = _frame_to_bars(frames.get(symbol))
            if bars:
                bars_by_code[symbol] = bars
            else:
                missing.append(symbol)

        if missing:
            semaphore = asyncio.Semaphore(8)

            async def fetch(symbol):
                async with semaphore:
                    try:
                        return symbol, await market_data.get_daily_bars(symbol, 160, force_refresh=refresh)
                    except Exception:
                        return symbol, None

            for symbol, bars in await asyncio.gather(*(fetch(symbol) for symbol in missing)):
                if bars:
                    bars_by_code[symbol] = bars

        for symbol in order:
            bars = bars_by_code.get(symbol)
            if bars:
                items.append({'code': symbol, 'name': names[symbol], 'bars': bars})
        return {
            'items': items,
            'universe_size': len(order),
            'total_market': 0,
            'note': f'基于本地日线数据，覆盖当前 {len(order)} 只持仓与监控股票',
        }

    @staticmethod
    async def _load_market_universe(refresh: bool = False):
        ranked = await market_data.get_market_ranked_symbols(
            limit=_MARKET_SAMPLE_SIZE,
            force_refresh=refresh,
        )
        candidates = ranked['items']
        semaphore = asyncio.Semaphore(10)

        async def load(item):
            async with semaphore:
                try:
                    bars = await market_data.get_daily_bars(item['code'], 160, force_refresh=refresh)
                except Exception as exc:
                    logger.warning('全市场样本 %s 日线获取失败: %s', item['code'], type(exc).__name__)
                    return None
                return {'code': item['code'], 'name': item['name'], 'bars': bars}

        loaded = await asyncio.gather(*(load(item) for item in candidates))
        items = [item for item in loaded if item]
        return {
            'items': items,
            'universe_size': len(candidates),
            'total_market': ranked.get('total', 0),
            'note': (
                f"按成交额取全市场前 {len(candidates)} 只活跃样本"
                f"（全市场共 {ranked.get('total', 0)} 只 A 股），首次扫描后缓存 30 分钟"
            ),
        }

    @classmethod
    async def screen(
        cls,
        strategy: str = 'macd',
        mode: str | None = None,
        pool: str = 'watchlist',
        refresh: bool = False,
    ) -> dict:
        if strategy not in STRATEGIES:
            raise ValueError('不支持的选股策略')
        strategy_info = STRATEGIES[strategy]
        mode = mode or strategy_info['default_mode']
        if mode not in strategy_info['modes']:
            raise ValueError('不支持的策略模式')
        if pool not in POOLS:
            raise ValueError('不支持的股票池')

        now = time.monotonic()
        cache_key = (strategy, mode, pool)
        cached = _result_cache.get(cache_key)
        if not refresh and cached and cached[0] > now:
            return cached[1]

        effective_pool = pool
        fallback = False
        try:
            if pool == 'market':
                universe = await cls._load_market_universe(refresh=refresh)
            else:
                universe = await cls._load_watchlist_universe(refresh=refresh)
        except Exception as exc:
            if pool != 'market':
                raise
            logger.warning('全市场选股池不可用，回退到持仓 + 监控池: %s', str(exc)[:120])
            effective_pool = 'watchlist'
            fallback = True
            universe = await cls._load_watchlist_universe(refresh=refresh)

        results = []
        scanned_count = 0
        data_dates = []
        for item in universe['items']:
            if len(item['bars']) < 40:
                continue
            try:
                evaluated = evaluate_stock(strategy, mode, item['code'], item['name'], item['bars'])
            except Exception as exc:
                logger.warning('选股计算 %s 失败: %s', item['code'], type(exc).__name__)
                continue
            scanned_count += 1
            data_dates.append(item['bars'][-1]['date'])
            if evaluated:
                results.append(evaluated)

        results.sort(key=lambda item: (item['score'], item.get('metrics', {}).get('volume_ratio') or 0), reverse=True)
        for index, item in enumerate(results, start=1):
            item['rank'] = index

        note = universe.get('note') or ''
        if fallback:
            note = '全市场活跃列表暂时不可用，已回退到持仓 + 监控池结果'
        if not results:
            note = f"{note}；当前筛选条件下暂无命中，可切换策略模式或股票池"

        data = {
            'strategy': strategy,
            'strategy_label': strategy_info['label'],
            'mode': mode,
            'mode_label': strategy_info['modes'][mode]['label'],
            'mode_description': strategy_info['modes'][mode]['description'],
            'pool': effective_pool,
            'pool_label': POOLS[effective_pool],
            'requested_pool': pool,
            'summary': {
                'matched_count': len(results),
                'scanned_count': scanned_count,
                'universe_size': universe.get('universe_size', 0),
                'total_market': universe.get('total_market', 0),
                'universe_label': POOLS[effective_pool],
                'universe_note': note,
                'data_as_of': max(data_dates) if data_dates else None,
                'fallback': fallback,
            },
            'results': results,
        }
        _result_cache[cache_key] = (time.monotonic() + _CACHE_SECONDS, data)
        return data
