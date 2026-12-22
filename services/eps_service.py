import asyncio
import math
import os
import threading
import time

import akshare as ak

from utils.logger import get_logger

logger = get_logger('fetch_eps')

_failure_until: dict[str, float] = {}
_failure_lock = threading.Lock()


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, '').strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if math.isfinite(value) and value > 0 else default


def _is_in_backoff(stock_code: str) -> bool:
    with _failure_lock:
        return time.monotonic() < _failure_until.get(stock_code, 0)


def _mark_failure(stock_code: str) -> None:
    ttl = _env_float('EPS_FAILURE_TTL_SECONDS', 600)
    with _failure_lock:
        _failure_until[stock_code] = time.monotonic() + ttl


def _clear_failure(stock_code: str) -> None:
    with _failure_lock:
        _failure_until.pop(stock_code, None)


def clear_eps_cache() -> None:
    with _failure_lock:
        _failure_until.clear()


def _fetch_eps_forecast(stock_code):
    profit_forecast = ak.stock_profit_forecast_ths(symbol=stock_code)
    if profit_forecast is None or profit_forecast.empty:
        return None
    earliest_year = profit_forecast['年度'].min()
    current_year_data = profit_forecast[profit_forecast['年度'] == earliest_year]
    if current_year_data.empty:
        return None
    eps_forecast = float(current_year_data['均值'].iloc[0])
    if not math.isfinite(eps_forecast):
        return None
    return eps_forecast


def get_current_year_eps_forecast(stock_code):
    """获取当前年度每股收益预测均值（同步，带失败退避）"""
    if _is_in_backoff(stock_code):
        return None
    try:
        eps_forecast = _fetch_eps_forecast(stock_code)
    except Exception as e:
        _mark_failure(stock_code)
        logger.error(f"获取 {stock_code} 数据失败: {e}")
        return None

    if eps_forecast is None:
        _mark_failure(stock_code)
        return None
    _clear_failure(stock_code)
    return eps_forecast


async def get_current_year_eps_forecast_async(stock_code, timeout=None):
    """获取当前年度每股收益预测均值（异步，带超时与失败退避）"""
    if _is_in_backoff(stock_code):
        return None
    if timeout is None:
        timeout = _env_float('EPS_TIMEOUT_SECONDS', 8)
    try:
        eps_forecast = await asyncio.wait_for(
            asyncio.to_thread(_fetch_eps_forecast, stock_code),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        _mark_failure(stock_code)
        logger.warning(f"获取 {stock_code} EPS 预测超时 ({timeout:.1f}s)")
        return None
    except Exception as e:
        _mark_failure(stock_code)
        logger.error(f"获取 {stock_code} EPS 预测失败: {e}")
        return None

    if eps_forecast is None:
        _mark_failure(stock_code)
        return None
    _clear_failure(stock_code)
    return eps_forecast


def main():
    """主函数"""
    stock_code = '600900'  # 长江电力

    eps_forecast = get_current_year_eps_forecast(stock_code)

    if eps_forecast:
        logger.info(f"{stock_code} 当前年度每股收益预测均值: {eps_forecast}元")
    else:
        logger.warning(f"{stock_code} 获取预测数据失败")


if __name__ == '__main__':
    main()
