# services/portfolio_service.py
import asyncio
import math
import os
import time
import weakref

import akshare as ak
import requests

from repositories.portfolio_repository import StockRepository
from utils.logger import get_logger

logger = get_logger('portfolio')


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, '').strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if math.isfinite(value) and value > 0 else default


class PortfolioService:
    """投资组合业务逻辑"""

    _spot_cache: dict = {}
    _spot_cache_ttl = 30
    _spot_cache_locks: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
    _spot_failure_until = 0.0
    _quote_failure_cache: dict[str, float] = {}

    @classmethod
    def _get_spot_lock(cls) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lock = cls._spot_cache_locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            cls._spot_cache_locks[loop] = lock
        return lock

    @classmethod
    def reset_caches(cls) -> None:
        cls._spot_cache = {}
        cls._spot_failure_until = 0.0
        cls._quote_failure_cache.clear()
        cls._holding_cache.clear()

    @staticmethod
    def _normalize_code(stock_code: str) -> str:
        code = stock_code.lower()
        if code.startswith(('sh', 'sz', 'bj')):
            return code[2:]
        return code

    @classmethod
    async def _get_spot_snapshot(cls) -> dict[str, tuple[float, float, float]]:
        """Load the latest A-share snapshot from AKShare/Eastmoney."""
        now = time.monotonic()
        if cls._spot_cache and now - cls._spot_cache['all'][0] < cls._spot_cache_ttl:
            return cls._spot_cache['all'][1]
        if now < cls._spot_failure_until:
            return {}

        async with cls._get_spot_lock():
            now = time.monotonic()
            if cls._spot_cache and now - cls._spot_cache['all'][0] < cls._spot_cache_ttl:
                return cls._spot_cache['all'][1]
            if now < cls._spot_failure_until:
                return {}

            try:
                timeout = _env_float('SPOT_TIMEOUT_SECONDS', 10)
                dataframe = await asyncio.wait_for(
                    asyncio.to_thread(ak.stock_zh_a_spot_em),
                    timeout=timeout,
                )
                if dataframe is None or dataframe.empty:
                    raise RuntimeError('AKShare 行情快照为空')

                columns = set(dataframe.columns)
                required = {'代码', '最新价'}
                if not required.issubset(columns):
                    raise RuntimeError(f'行情快照缺少字段: {required - columns}')

                snapshot = {}
                for values in dataframe.to_dict('records'):
                    code = str(values.get('代码', '')).zfill(6)
                    try:
                        price = float(values.get('最新价'))
                    except (TypeError, ValueError):
                        continue
                    if price <= 0 or not math.isfinite(price):
                        continue
                    dividend_yield = values.get('股息率-动态')
                    try:
                        dividend_yield = float(dividend_yield)
                        if not math.isfinite(dividend_yield):
                            raise ValueError
                    except (TypeError, ValueError):
                        snapshot[code] = (price, None, None)
                        continue
                    dividend = price * dividend_yield / 100 if dividend_yield > 0 else 0
                    snapshot[code] = (price, dividend, dividend_yield)
            except Exception as exc:
                ttl = _env_float('SPOT_FAILURE_TTL_SECONDS', 60)
                cls._spot_failure_until = time.monotonic() + ttl
                logger.warning(f'AKShare/东方财富行情不可用，切换腾讯行情: {exc}')
                return {}

            cls._spot_failure_until = 0.0
            cls._spot_cache = {'all': (time.monotonic(), snapshot)}
            return snapshot

    @staticmethod
    async def _fetch_tencent_price(stock_code: str) -> tuple:
        code = stock_code.lower()
        if not code.startswith(('sh', 'sz', 'bj')):
            code = ('sh' if code.startswith(('5', '6')) else 'bj' if code.startswith(('4', '8', '92')) else 'sz') + code

        def request_quote() -> float | None:
            response = requests.get(
                f'https://qt.gtimg.cn/q={code}',
                timeout=_env_float('QUOTE_HTTP_TIMEOUT_SECONDS', 5),
                headers={'User-Agent': 'Mozilla/5.0'},
            )
            response.raise_for_status()
            fields = response.text.split('~')
            if len(fields) <= 3:
                return None
            price = float(fields[3])
            return price if math.isfinite(price) and price > 0 else None

        try:
            price = await asyncio.to_thread(request_quote)
            if price is not None:
                return stock_code, price, None, None
        except Exception as exc:
            logger.error(f'腾讯行情获取 {stock_code} 失败: {str(exc)[:100]}')
        return stock_code, None, None, None

    @staticmethod
    async def _fetch_hithink_price(stock_code: str) -> tuple | None:
        """Fetch a quote from Tonghuashun's official snapshot API."""
        api_key = os.getenv('HITHINK_FINANCE_API_KEY', '').strip()
        if not api_key:
            return None

        code = PortfolioService._normalize_code(stock_code)
        exchange = 'SH' if code.startswith(('5', '6')) else 'BJ' if code.startswith(('4', '8', '92')) else 'SZ'
        thscode = f'{code}.{exchange}'

        def request_quote() -> dict:
            response = requests.get(
                'https://fuyao.aicubes.cn/api/a-share/prices/snapshot',
                params={'thscodes': thscode},
                headers={'X-api-key': api_key, 'User-Agent': 'Tidewatch/1.0'},
                timeout=_env_float('QUOTE_HTTP_TIMEOUT_SECONDS', 5),
            )
            response.raise_for_status()
            payload = response.json()
            if isinstance(payload, dict):
                return payload
            return {}

        try:
            payload = await asyncio.to_thread(request_quote)
            records = payload.get('data', payload.get('items', payload))
            if isinstance(records, dict):
                records = [records]
            if not isinstance(records, list) or not records:
                return None

            quote = records[0]
            if not isinstance(quote, dict):
                return None
            price = next(
                (quote.get(key) for key in ('price', 'latest', 'latest_price', 'close') if quote.get(key) is not None),
                None,
            )
            if price is None:
                return None
            price = float(price)
            if not math.isfinite(price) or price <= 0:
                return None
            if quote.get('dividend_yield', quote.get('dividendYield')) is None:
                return stock_code, price, None, None
            dividend_yield = float(
                quote.get('dividend_yield', quote.get('dividendYield', 0)) or 0
            )
            if not math.isfinite(dividend_yield):
                return stock_code, price, None, None
            dividend = price * dividend_yield / 100 if dividend_yield > 0 else 0
            return stock_code, price, dividend, dividend_yield
        except Exception as exc:
            logger.warning(f'同花顺行情获取 {stock_code} 失败: {str(exc)[:120]}')
            return None

    @staticmethod
    async def _fetch_ths_web_quote(stock_code):
        from services.ths_market import quote
        try:
            price, _ = await asyncio.to_thread(quote, stock_code)
            if price is None or not math.isfinite(float(price)) or float(price) <= 0:
                return None
            return stock_code, float(price), None, None
        except Exception as exc:
            logger.warning("同花顺报价 %s 不可用 (%s)", stock_code, type(exc).__name__)
            return None

    @classmethod
    async def _fetch_stock_price_from_providers(cls, stock_code: str) -> tuple:
        try:
            hithink_quote = await cls._fetch_hithink_price(stock_code)
            if hithink_quote:
                return hithink_quote
            ths_quote = await cls._fetch_ths_web_quote(stock_code)
            if ths_quote:
                return ths_quote
            tencent = await cls._fetch_tencent_price(stock_code)
            if tencent[1] is not None:
                return tencent

            quote = (await cls._get_spot_snapshot()).get(
                cls._normalize_code(stock_code)
            )
            if quote:
                return stock_code, *quote
            return tencent
        except Exception as e:
            logger.error(f"获取 {stock_code} 实时价格失败: {str(e)[:100]}")
            return stock_code, None, None, None

    @classmethod
    async def _fetch_stock_price(cls, stock_code: str, *, ignore_backoff: bool = False) -> tuple:
        """异步获取单只股票实时价格

        Returns:
            tuple: (stock_code, current_price, dividend_ttm, dividend_yield_ttm)
        """
        now = time.monotonic()
        if not ignore_backoff:
            failure_until = cls._quote_failure_cache.get(stock_code, 0)
            if now < failure_until:
                return stock_code, None, None, None

        total_timeout = _env_float('QUOTE_TOTAL_TIMEOUT_SECONDS', 12)
        try:
            result = await asyncio.wait_for(
                cls._fetch_stock_price_from_providers(stock_code),
                timeout=total_timeout,
            )
        except asyncio.TimeoutError:
            logger.warning("获取 %s 实时价格超时 (%.1fs)", stock_code, total_timeout)
            result = (stock_code, None, None, None)

        if result[1] is None:
            ttl = _env_float('QUOTE_FAILURE_TTL_SECONDS', 30)
            cls._quote_failure_cache[stock_code] = time.monotonic() + ttl
        else:
            cls._quote_failure_cache.pop(stock_code, None)
        return result

    @classmethod
    async def get_real_time_price_async(cls, stock_code):
        """获取单只股票实时价格（异步方法）

        Returns:
            tuple: (stock_code, current_price, dividend_ttm, dividend_yield_ttm)
        """
        return await cls._fetch_stock_price(stock_code)

    @classmethod
    def get_real_time_price(cls, stock_code):
        """获取单只股票实时价格（同步方法，用于向后兼容）"""
        return asyncio.run(cls.get_real_time_price_async(stock_code))

    # 只缓存公开行情，每次仍从数据库读取持仓数量和成本。
    _holding_cache = {}
    _pending_quotes = {}

    @classmethod
    async def _holding_quote(cls, code, limit, refresh=False):
        from services.dividends import dividend_ttm

        now = time.monotonic()
        cached = cls._holding_cache.get(code)
        if not refresh and cached and now < cached[0]:
            return cached[1]

        key = (asyncio.get_running_loop(), code)
        if key in cls._pending_quotes:
            return await asyncio.shield(cls._pending_quotes[key])

        async def fetch():
            try:
                async with limit:
                    quote, cash = await asyncio.gather(
                        cls._fetch_stock_price(code, ignore_backoff=refresh),
                        asyncio.to_thread(dividend_ttm, code),
                        return_exceptions=True,
                    )
                if isinstance(quote, BaseException):
                    raise quote
                _, price, dividend, rate = quote
                if isinstance(cash, BaseException):
                    logger.warning("分红明细 %s 获取失败 (%s)", code, type(cash).__name__)
                elif cash is not None and price and price > 0:
                    dividend, rate = cash, cash / price * 100
                result = (code, price, dividend, rate)
                if price and price > 0:
                    cls._holding_cache[code] = (time.monotonic() + 30, result)
                return result
            finally:
                cls._pending_quotes.pop(key, None)

        task = asyncio.create_task(fetch())
        cls._pending_quotes[key] = task
        return await asyncio.shield(task)

    @staticmethod
    async def get_portfolio_data(refresh=False):
        """获取完整投资组合数据

        Returns:
            tuple: (rows_list, summary_dict)
        """
        start_time = time.time()

        stocks = await StockRepository.get_all()
        if not stocks:
            logger.warning("投资组合为空")
            return [], {'market_value': 0, 'profit': 0, 'annual_dividend': 0, 'cost_dividend_yield': None}

        stock_codes = [stock.code for stock in stocks]
        logger.info(f"开始获取 {len(stock_codes)} 只股票的实时价格")

        limit = asyncio.Semaphore(8)
        tasks = [PortfolioService._holding_quote(code, limit, refresh) for code in stock_codes]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        results = [
            (None, None, None, None) if isinstance(result, Exception) else result
            for result in results
        ]

        stock_data_map = {
            r[0]: {'price': r[1], 'div': r[2], 'div_yield': r[3]}
            for r in results if r[0]
        }

        rows = []
        total = {'market_value': 0, 'profit': 0, 'annual_dividend': 0}

        for stock in stocks:
            code = stock.code
            name = stock.name
            cost_price = round(float(stock.cost_price), 2)
            shares = stock.shares

            data = stock_data_map.get(code, {})
            current_price = data.get('price') or cost_price

            row = {
                'code': code,
                'name': name,
                'cost_price': cost_price,
                'shares': shares,
                'current_price': current_price,
                'market_value': round(current_price * shares, 2),
                'profit': round((current_price - cost_price) * shares, 2),
                'dividend_available': data.get('div_yield') is not None,
                'dividend_per_share': data.get('div') or 0,
                'dividend_yield': data.get('div_yield') or 0,
            }
            row['annual_dividend_income'] = round(row['dividend_per_share'] * shares, 2)

            row['cost_dividend_yield'] = (
                round(row['dividend_per_share'] / cost_price * 100, 2)
                if row['dividend_available'] and cost_price > 0 else None
            )
            rows.append(row)
            total['market_value'] += row['market_value']
            total['profit'] += row['profit']
            total['annual_dividend'] += row['annual_dividend_income']

        total['dividend_complete'] = all(row['dividend_available'] for row in rows)
        total_cost = sum(row['cost_price'] * row['shares'] for row in rows)
        total['cost_dividend_yield'] = (
            round(total['annual_dividend'] / total_cost * 100, 2)
            if total['dividend_complete'] and total_cost > 0 else None
        )
        if total['market_value'] > 0:
            total['dividend_yield'] = round(total['annual_dividend'] / total['market_value'] * 100, 2)
        else:
            total['dividend_yield'] = 0

        elapsed = time.time() - start_time
        logger.info(f"投资组合数据获取完成，总市值: {total['market_value']}, 盈亏: {total['profit']}, 耗时: {elapsed:.2f}秒")

        return rows, total
