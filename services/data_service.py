from services import ths_market
import pandas as pd
import asyncio
import time
from repositories.cache_repository import MonitorDataCacheRepository
from repositories.eps_cache_repository import EpsCacheRepository
from utils.db import DatabaseUnavailableError
from utils.kline_utils import resample_kline
from utils.logger import get_logger
from utils.stock_code import normalize_stock_code, strip_stock_prefix

logger = get_logger('data_service')


class DataService:
    """数据获取服务"""

    @staticmethod
    def calculate_ema(prices, period):
        if len(prices) < period:
            return None
        if not isinstance(prices, pd.Series):
            prices = pd.Series(prices)
        ema = prices.ewm(span=period, adjust=False).mean()
        return round(ema.iloc[-1], 2)

    @staticmethod
    async def get_stock_kline_data(stock_code, period='daily', count=250):
        from services.kline_service import KlineService

        df = await KlineService.get_kline_with_cache(stock_code, period, count)
        if df is not None:
            return df

        try:
            symbol = normalize_stock_code(stock_code)
            logger.info(f'使用 API 获取 {stock_code} 的 K 线数据')
            loop = asyncio.get_event_loop()
            df = await loop.run_in_executor(
                None,
                lambda: ths_market.history(symbol, start_date='20200101', end_date='20500101')
            )

            if df is None or df.empty:
                logger.warning(f'获取 {stock_code} K 线数据为空')
                return None

            if 'date' in df.columns and 'close' in df.columns:
                df = df.rename(columns={'date': '日期', 'open': '开盘', 'close': '收盘', 'high': '最高', 'low': '最低'})

            df = resample_kline(df, period, {
                'date': '日期',
                'open': '开盘',
                'close': '收盘',
                'high': '最高',
                'low': '最低',
                'volume': 'volume',
                'amount': 'amount',
            })

            if len(df) > count:
                df = df.tail(count)
            return df
        except DatabaseUnavailableError:
            raise
        except Exception as exc:
            logger.error(f'获取 {stock_code} K 线数据失败: {exc}')
            return None

    @staticmethod
    async def get_eps_forecast_async(stock_code):
        eps_value = await EpsCacheRepository.get(stock_code)
        if eps_value is not None:
            return eps_value

        code = DataService._strip_exchange_prefix(stock_code)
        try:
            from services.eps_service import get_current_year_eps_forecast_async
            eps = await get_current_year_eps_forecast_async(code)
            if eps is not None:
                await EpsCacheRepository.set(stock_code, eps)
            return eps
        except DatabaseUnavailableError:
            raise
        except Exception as exc:
            logger.error(f'获取 {stock_code} EPS 预测失败: {exc}')
            return None

    @staticmethod
    def get_eps_forecast(stock_code):
        return asyncio.run(DataService.get_eps_forecast_async(stock_code))

    @staticmethod
    def _strip_exchange_prefix(stock_code):
        return strip_stock_prefix(stock_code)

    @staticmethod
    def _get_reasonable_pe_range(monitor_config):
        return (
            monitor_config.reasonable_pe_min if monitor_config else 15,
            monitor_config.reasonable_pe_max if monitor_config else 20,
        )

    @staticmethod
    def _build_monitor_result(stock_code, stock_name, timeframe, current_price, monitor_config, ema_values, eps_forecast=None):
        pe_min, pe_max = DataService._get_reasonable_pe_range(monitor_config)
        return {
            'code': stock_code,
            'name': stock_name,
            'current_price': round(current_price, 2),
            'ema144': ema_values['ema144'],
            'ema188': ema_values['ema188'],
            'ema5': ema_values['ema5'],
            'ema10': ema_values['ema10'],
            'ema20': ema_values['ema20'],
            'ema30': ema_values['ema30'],
            'ema60': ema_values['ema60'],
            'ema7': ema_values['ema7'],
            'ema21': ema_values['ema21'],
            'ema42': ema_values['ema42'],
            'eps_forecast': eps_forecast,
            'timeframe': timeframe,
            'reasonable_pe_min': pe_min,
            'reasonable_pe_max': pe_max,
        }

    @staticmethod
    def _extract_cached_monitor_result(stock, monitor_config, cached):
        return {
            'code': stock.code,
            'name': stock.name,
            'current_price': cached.current_price,
            'ema144': cached.ema144,
            'ema188': cached.ema188,
            'ema5': cached.ema5,
            'ema10': cached.ema10,
            'ema20': cached.ema20,
            'ema30': cached.ema30,
            'ema60': cached.ema60,
            'ema7': cached.ema7,
            'ema21': cached.ema21,
            'ema42': cached.ema42,
            'eps_forecast': cached.eps_forecast,
            'timeframe': stock.timeframe,
            'reasonable_pe_min': monitor_config.reasonable_pe_min if monitor_config else 15,
            'reasonable_pe_max': monitor_config.reasonable_pe_max if monitor_config else 20,
        }

    @staticmethod
    def _calculate_trend_emas(closing_prices, timeframe):
        values = {
            'ema5': None,
            'ema10': None,
            'ema20': None,
            'ema30': None,
            'ema60': None,
            'ema7': None,
            'ema21': None,
            'ema42': None,
        }
        if timeframe == '1d' and len(closing_prices) >= 20:
            values['ema5'] = DataService.calculate_ema(closing_prices, 5)
            values['ema10'] = DataService.calculate_ema(closing_prices, 10)
            values['ema20'] = DataService.calculate_ema(closing_prices, 20)
        elif timeframe == '2d' and len(closing_prices) >= 60:
            values['ema10'] = DataService.calculate_ema(closing_prices, 10)
            values['ema30'] = DataService.calculate_ema(closing_prices, 30)
            values['ema60'] = DataService.calculate_ema(closing_prices, 60)
        elif timeframe == '3d' and len(closing_prices) >= 42:
            values['ema7'] = DataService.calculate_ema(closing_prices, 7)
            values['ema21'] = DataService.calculate_ema(closing_prices, 21)
            values['ema42'] = DataService.calculate_ema(closing_prices, 42)
        return values

    @staticmethod
    def _build_monitor_result_from_market_data(stock, monitor_config, kline_data, current_price, eps_forecast=None):
        stock_code = stock.code
        stock_name = stock.name
        timeframe = stock.timeframe

        if current_price is None:
            logger.warning(f'无法获取 {stock_code} 的当前价格')
            return None
        kline_data = resample_kline(kline_data, timeframe)
        if kline_data is None or len(kline_data) < 188:
            logger.warning(f'无法获取 {stock_code} 的足够 K 线数据')
            return None

        closing_prices = kline_data['收盘']
        ema144 = DataService.calculate_ema(closing_prices, 144)
        ema188 = DataService.calculate_ema(closing_prices, 188)
        if ema144 is None or ema188 is None:
            logger.warning(f'无法计算 {stock_code} 的 EMA 值')
            return None

        ema_values = DataService._calculate_trend_emas(closing_prices, timeframe)
        ema_values['ema144'] = ema144
        ema_values['ema188'] = ema188
        return DataService._build_monitor_result(
            stock_code, stock_name, timeframe, current_price, monitor_config, ema_values, eps_forecast
        )

    @staticmethod
    async def process_monitor_stock_with_data(stock, monitor_config, kline_data, current_price):
        try:
            return DataService._build_monitor_result_from_market_data(stock, monitor_config, kline_data, current_price)
        except Exception as exc:
            logger.error(f'处理 {stock.code} 时出错: {exc}')
            return None

    @staticmethod
    async def process_monitor_stock_uncached_with_kline(stock, monitor_config, kline_data):
        from services.portfolio_service import PortfolioService
        try:
            _, current_price, _, _ = await PortfolioService.get_real_time_price_async(stock.code)
            return DataService._build_monitor_result_from_market_data(stock, monitor_config, kline_data, current_price)
        except Exception as exc:
            logger.error(f'处理 {stock.code} 时出错: {exc}')
            return None

    @staticmethod
    async def process_monitor_stock_uncached(stock, monitor_config):
        from services.portfolio_service import PortfolioService
        try:
            _, current_price, _, _ = await PortfolioService.get_real_time_price_async(stock.code)
            kline_data = await DataService.get_stock_kline_data(stock.code, '1d', count=1000)
            eps_forecast = await DataService.get_eps_forecast_async(stock.code)
            return DataService._build_monitor_result_from_market_data(
                stock,
                monitor_config,
                kline_data,
                current_price,
                eps_forecast,
            )
        except DatabaseUnavailableError:
            raise
        except Exception as exc:
            logger.error(f'处理 {stock.code} 时出错: {exc}')
            return None

    @staticmethod
    async def process_monitor_stock(stock, monitor_config):
        from services.portfolio_service import PortfolioService
        try:
            cached = await MonitorDataCacheRepository.get_by_code_and_timeframe(stock.code, stock.timeframe, 30)
            if cached:
                return DataService._extract_cached_monitor_result(stock, monitor_config, cached)

            _, current_price, _, _ = await PortfolioService.get_real_time_price_async(stock.code)
            kline_data = await DataService.get_stock_kline_data(stock.code, '1d', count=1000)
            return DataService._build_monitor_result_from_market_data(stock, monitor_config, kline_data, current_price)
        except DatabaseUnavailableError:
            raise
        except Exception as exc:
            logger.error(f'处理 {stock.code} 时出错: {exc}')
            return None

    @staticmethod
    async def get_monitor_data(refresh=False):
        start_time = time.time()
        logger.info('开始获取监控数据...')
        from repositories.monitor_repository import MonitorStockRepository
        from repositories.kline_repository import KlineRepository
        from services.portfolio_service import PortfolioService

        deleted = await MonitorDataCacheRepository.clean_old_data(1)
        if deleted > 0:
            logger.info(f'清理了 {deleted} 条过期缓存')

        monitor_stocks = await MonitorStockRepository.get_enabled()
        logger.info(f'从数据库加载了 {len(monitor_stocks)} 只监控股票')

        cached_results = []
        uncached_stocks = list(monitor_stocks)
        price_map = {}
        prices_include_uncached = False
        if not refresh:
            code_timeframe_pairs = [(stock.code, stock.timeframe) for stock in monitor_stocks]
            cache_results = await MonitorDataCacheRepository.get_batch_by_code_and_timeframe(code_timeframe_pairs, 30)

            uncached_stocks = []
            for stock in monitor_stocks:
                key = (stock.code, stock.timeframe)
                if key in cache_results:
                    cached_results.append(DataService._extract_cached_monitor_result(stock, stock, cache_results[key]))
                else:
                    uncached_stocks.append(stock)
        else:
            # EMA 仅随 K 线更新变化，K 线更新后会清空此缓存；刷新行情时复用缓存的 EMA 字段
            code_timeframe_pairs = [(stock.code, stock.timeframe) for stock in monitor_stocks]
            cache_results = await MonitorDataCacheRepository.get_batch_by_code_and_timeframe(code_timeframe_pairs, None)

            reusable = {}
            uncached_stocks = []
            for stock in monitor_stocks:
                key = (stock.code, stock.timeframe)
                if key in cache_results:
                    reusable[key] = cache_results[key]
                else:
                    uncached_stocks.append(stock)

            if reusable:
                price_map = await PortfolioService.get_batch_prices(
                    [stock.code for stock in monitor_stocks], force_refresh=True
                )
                prices_include_uncached = True
                for stock in monitor_stocks:
                    cached = reusable.get((stock.code, stock.timeframe))
                    if cached is None:
                        continue
                    result = DataService._extract_cached_monitor_result(stock, stock, cached)
                    fresh_price = price_map.get(stock.code)
                    if fresh_price is not None and fresh_price > 0:
                        result['current_price'] = round(fresh_price, 2)
                    cached_results.append(result)

        logger.info(f'从缓存获取 {len(cached_results)} 只股票，需要重新获取 {len(uncached_stocks)} 只股票')
        new_results = []

        if uncached_stocks:
            uncached_codes = [stock.code for stock in uncached_stocks]

            price_start = time.time()
            if refresh:
                if not prices_include_uncached:
                    price_map = await PortfolioService.get_batch_prices(uncached_codes, force_refresh=True)
                kline_data_dict = await KlineRepository.get_batch_by_codes(uncached_codes, limit=1000)
            else:
                kline_data_dict, price_map = await asyncio.gather(
                    KlineRepository.get_batch_by_codes(uncached_codes, limit=1000),
                    PortfolioService.get_batch_prices(uncached_codes, force_refresh=refresh),
                )

            logger.info(
                f'获取 {len(uncached_stocks)} 只股票 K线及实时价格，耗时: {time.time() - price_start:.2f}s'
            )

            process_start = time.time()
            tasks = [
                DataService.process_monitor_stock_with_data(stock, stock, kline_data_dict.get(stock.code), price_map.get(stock.code))
                for stock in uncached_stocks
            ]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            logger.info(f'并发处理 {len(uncached_stocks)} 只股票，耗时: {time.time() - process_start:.2f}s')

            for result in results:
                if isinstance(result, Exception):
                    logger.error(f'处理异常: {result}')
                elif result:
                    new_results.append(result)
                    logger.debug(f"成功处理 {result['code']} {result['name']}")

        all_results = cached_results + new_results
        all_stocks_need_eps = [result for result in all_results if result.get('eps_forecast') is None]
        if all_stocks_need_eps:
            eps_start = time.time()
            logger.info(f'开始批量获取 {len(all_stocks_need_eps)} 只股票的 EPS 预测...')
            codes = [result['code'] for result in all_stocks_need_eps]
            cached_eps = await EpsCacheRepository.get_batch(codes)

            cached_stocks = []
            uncached_eps_stocks = []
            for stock in all_stocks_need_eps:
                code = stock['code']
                if code in cached_eps:
                    stock['eps_forecast'] = cached_eps[code]
                    cached_stocks.append(stock)
                else:
                    uncached_eps_stocks.append(stock)

            logger.info(f'从缓存获取 {len(cached_stocks)} 只股票的 EPS，需要重新获取 {len(uncached_eps_stocks)} 只')
            if uncached_eps_stocks:
                from services.eps_service import get_current_year_eps_forecast_async

                semaphore = asyncio.Semaphore(5)

                async def fetch_eps(stock_item):
                    code = DataService._strip_exchange_prefix(stock_item['code'])
                    async with semaphore:
                        return stock_item, await get_current_year_eps_forecast_async(code)

                eps_pairs = await asyncio.gather(*(fetch_eps(stock) for stock in uncached_eps_stocks))
                eps_to_cache = []
                for stock, eps in eps_pairs:
                    stock['eps_forecast'] = eps
                    if eps is not None:
                        eps_to_cache.append((stock['code'], eps))
                for code, eps in eps_to_cache:
                    await EpsCacheRepository.set(code, eps)

            logger.info(f'批量获取 EPS 完成，耗时: {time.time() - eps_start:.2f}s')

        # 仅写入本次重新计算的记录，避免刷新已有缓存的 refreshed_at 导致缓存永不过期
        cache_data_list = []
        for result in new_results:
            cache_data_list.append({
                'code': result['code'],
                'timeframe': result['timeframe'],
                'current_price': result['current_price'],
                'ema144': result['ema144'],
                'ema188': result['ema188'],
                'ema5': result['ema5'],
                'ema10': result['ema10'],
                'ema20': result['ema20'],
                'ema30': result['ema30'],
                'ema60': result['ema60'],
                'ema7': result['ema7'],
                'ema21': result['ema21'],
                'ema42': result['ema42'],
                'eps_forecast': result['eps_forecast'],
            })

        if cache_data_list:
            cache_save_start = time.time()
            await MonitorDataCacheRepository.save_batch(cache_data_list)
            logger.info(f'批量保存缓存数据，耗时: {time.time() - cache_save_start:.2f}s')

        elapsed = time.time() - start_time
        logger.info(f'获取监控数据完成，共 {len(all_results)} 只股票，耗时: {elapsed:.2f}s')
        return all_results
