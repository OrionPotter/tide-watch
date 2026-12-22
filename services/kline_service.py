from dataclasses import dataclass, field
from datetime import datetime, timedelta
import asyncio
import os
import time

from repositories.cache_repository import MonitorDataCacheRepository
from repositories.kline_repository import KlineRepository
from repositories.monitor_repository import MonitorStockRepository
from repositories.stock_list_repository import StockListRepository
from services import ths_market
from utils.db import DatabaseUnavailableError
from utils.kline_utils import resample_kline
from utils.logger import get_logger
from utils.stock_code import normalize_stock_code, try_normalize_stock_code


logger = get_logger('kline_service')


@dataclass
class BatchUpdateResult:
    all_success: bool = True
    succeeded_codes: list[str] = field(default_factory=list)
    success_count: int = 0
    total: int = 0


class KlineService:
    """K线管理服务（异步版本）"""

    _update_state = {
        'running': False,
        'started_at': None,
        'finished_at': None,
        'success': None,
        'message': None,
        'processed': 0,
        'succeeded': 0,
        'total': 0,
        'force_update': None,
    }

    @staticmethod
    def get_update_status() -> dict:
        return dict(KlineService._update_state)

    @staticmethod
    async def update_single_kline_async(code, force_update=False, latest_date=None):
        """异步更新单只股票K线数据（只获取数据，不保存）"""
        canonical = try_normalize_stock_code(code)
        try:
            symbol = normalize_stock_code(code)
        except ValueError:
            logger.warning("股票代码格式不正确，跳过 K 线更新: %s", code)
            return False, canonical or code, None

        try:
            if force_update:
                latest = latest_date if latest_date is not None else await KlineRepository.get_latest_date(symbol)
                if latest:
                    start_date = datetime.strptime(str(latest)[:10], '%Y-%m-%d').strftime('%Y%m%d')
                else:
                    start_date = '20210101'
            else:
                latest = latest_date if latest_date is not None else await KlineRepository.get_latest_date(symbol)
                if latest:
                    next_day = (datetime.strptime(str(latest)[:10], '%Y-%m-%d') + timedelta(days=1)).strftime('%Y%m%d')
                    start_date = next_day
                else:
                    start_date = '20210101'

            end_date = datetime.now().strftime('%Y%m%d')
            if start_date > end_date:
                return True, symbol, None

            loop = asyncio.get_event_loop()
            df = await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    lambda: ths_market.history(symbol, start_date=start_date, end_date=end_date)
                ),
                timeout=120
            )

            if df is None or df.empty:
                return True, symbol, None

            if 'date' in df.columns and 'close' in df.columns:
                df = df.rename(columns={'date': '日期', 'open': '开盘', 'close': '收盘', 'high': '最高', 'low': '最低'})

            return True, symbol, df
        except asyncio.TimeoutError:
            logger.warning("获取 %s 数据超时", symbol)
            return False, symbol, None
        except Exception as e:
            logger.error("获取 %s 数据失败: %s", symbol, e)
            return False, symbol, None

    @staticmethod
    def update_single_kline(code, force_update=False):
        """同步包装器，用于向后兼容"""
        return asyncio.run(KlineService.update_single_kline_async(code, force_update))[0]

    @staticmethod
    def _add_prefix_to_code(code):
        """为股票代码添加前缀（sh/sz/bj）"""
        return try_normalize_stock_code(code)

    @staticmethod
    def _normalize_codes(codes):
        return list(dict.fromkeys(
            normalized for normalized in (try_normalize_stock_code(code) for code in codes if code) if normalized
        ))

    @staticmethod
    def _reset_progress(force_update):
        KlineService._update_state.update({
            'running': True,
            'started_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'finished_at': None,
            'success': None,
            'message': '正在更新 K 线',
            'processed': 0,
            'succeeded': 0,
            'total': 0,
            'force_update': force_update,
        })

    @staticmethod
    def _record_batch_progress(result: BatchUpdateResult):
        state = KlineService._update_state
        state['processed'] = state.get('processed', 0) + result.total
        state['succeeded'] = state.get('succeeded', 0) + result.success_count
        state['total'] = state['processed']

    @staticmethod
    async def _invalidate_caches():
        try:
            await MonitorDataCacheRepository.clear_all()
        except Exception as exc:
            logger.warning("清理监控数据缓存失败: %s", exc)
        try:
            from api.monitor_routes import clear_monitor_cache
            clear_monitor_cache()
        except Exception as exc:
            logger.warning("清理监控内存缓存失败: %s", exc)

    @staticmethod
    async def batch_update_kline_async(force_update=False, max_concurrent=None):
        """异步批量更新K线数据"""
        if KlineService._update_state.get('running'):
            logger.info("K线更新任务已在运行，跳过重复启动")
            return False

        if max_concurrent is None:
            max_concurrent = int(os.getenv('KLINE_UPDATE_CONCURRENT', '10'))

        KlineService._reset_progress(force_update)
        try:
            result = await KlineService._run_batch_update(force_update, max_concurrent)
            state = KlineService._update_state
            state['success'] = bool(result)
            state['message'] = 'K线更新完成' if result else 'K线更新完成，但存在失败项'
            return result
        except Exception as exc:
            logger.exception("K线更新任务失败: %s", exc)
            state = KlineService._update_state
            state['success'] = False
            state['message'] = 'K线更新失败'
            raise
        finally:
            try:
                await KlineService._invalidate_caches()
            finally:
                state = KlineService._update_state
                state['running'] = False
                state['finished_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    @staticmethod
    async def _run_batch_update(force_update, max_concurrent):
        update_all = os.getenv('UPDATE_ALL_STOCKS', 'false').lower() == 'true'

        if update_all:
            mode = "强制更新" if force_update else "增量更新"
            logger.info("开始%s所有股票的K线（分批处理）", mode)
            total_processed = 0
            batch_count = 0
            all_success = True
            attempted_codes = set()

            while True:
                stocks = await StockListRepository.get_pending_update(
                    limit=max_concurrent,
                    exclude_codes=list(attempted_codes),
                )
                if not stocks:
                    logger.info("所有股票已处理完成")
                    break

                raw_by_canonical = {}
                raw_codes = []
                for stock in stocks:
                    canonical = try_normalize_stock_code(stock.code)
                    raw_by_canonical[canonical] = stock.code
                    raw_codes.append(stock.code)
                attempted_codes.update(raw_codes)

                batch_count += 1
                codes = list(raw_by_canonical.keys())
                logger.info("批次 %s: 处理 %s 只股票", batch_count, len(codes))

                batch_result = await KlineService._process_batch(codes, max_concurrent, force_update)
                KlineService._record_batch_progress(batch_result)
                all_success = all_success and batch_result.all_success

                updated_codes = [
                    raw_by_canonical[code]
                    for code in batch_result.succeeded_codes
                    if code in raw_by_canonical
                ]
                if updated_codes:
                    await StockListRepository.update_last_update(updated_codes)

                total_processed += len(codes)
                logger.info("批次 %s 完成，累计处理 %s 只股票", batch_count, total_processed)
                if not batch_result.all_success:
                    logger.warning("批次 %s 存在失败股票，继续处理下一批", batch_count)

            logger.info("%s完成，共处理 %s 只股票", mode, total_processed)
            return all_success

        if force_update:
            stocks = await MonitorStockRepository.get_enabled()
            codes = [s.code for s in stocks]
            logger.info("强制更新 %s 只监控股票的K线", len(codes))
            result = await KlineService._process_batch(codes, max_concurrent, force_update)
            KlineService._record_batch_progress(result)
            return result.all_success

        codes = await KlineRepository.get_need_update(days=1)
        logger.info("增量更新 %s 只监控股票的K线", len(codes))
        result = await KlineService._process_batch(codes, max_concurrent, force_update)
        KlineService._record_batch_progress(result)
        return result.all_success

    @staticmethod
    async def _process_batch(codes, max_concurrent, force_update):
        """处理一批股票的K线更新"""
        normalized_codes = KlineService._normalize_codes(codes)
        if not normalized_codes:
            return BatchUpdateResult()
        codes = normalized_codes

        latest_dates = await KlineRepository.get_latest_dates_batch(codes)

        semaphore = asyncio.Semaphore(max_concurrent)

        async def update_with_semaphore(code):
            async with semaphore:
                return await KlineService.update_single_kline_async(code, force_update, latest_dates.get(code))

        tasks = [update_with_semaphore(code) for code in codes]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        kline_data_dict = {}
        succeeded_codes = []
        success_count = 0
        total = len(codes)
        no_data_count = 0
        error_count = 0

        for result in results:
            if isinstance(result, Exception):
                error_count += 1
                continue
            success, code, df = result
            if success:
                success_count += 1
                succeeded_codes.append(code)
                if df is not None and not df.empty:
                    kline_data_dict[code] = df
                else:
                    no_data_count += 1
            else:
                error_count += 1

        logger.info(
            "数据获取完成: %s 只有新数据, %s 只无新数据, %s 只失败",
            len(kline_data_dict), no_data_count, error_count,
        )

        if kline_data_dict:
            save_start = time.time()
            try:
                saved_count, _, records = await KlineRepository.save_all_batch(kline_data_dict)
            except Exception as exc:
                logger.error("批量保存失败: %s", exc)
                saved_count, records = 0, 0
                failed_codes = set(kline_data_dict)
                succeeded_codes = [code for code in succeeded_codes if code not in failed_codes]
                success_count = max(0, success_count - len(failed_codes))
            save_time = time.time() - save_start
            logger.info("批量保存完成: %s 只股票，%s 条记录，耗时: %.2f秒", saved_count, records, save_time)
        else:
            logger.info("没有新数据需要保存")

        if total and success_count == total:
            status = 'success'
        elif success_count > 0:
            status = 'partial'
        else:
            status = 'failed'
        await KlineRepository.record_update(success_count, total, status)

        logger.info("批次处理完成: %s/%s", success_count, total)
        return BatchUpdateResult(
            all_success=success_count == total,
            succeeded_codes=succeeded_codes,
            success_count=success_count,
            total=total,
        )

    @staticmethod
    def batch_update_kline(force_update=False, max_workers=3):
        """同步包装器，用于向后兼容"""
        max_concurrent = int(os.getenv('KLINE_UPDATE_CONCURRENT', '10'))
        return asyncio.run(KlineService.batch_update_kline_async(force_update, max_concurrent=max_concurrent))

    @staticmethod
    async def get_kline_with_cache(code, period='daily', count=250):
        """从本地数据库获取K线数据"""
        try:
            df = await KlineRepository.get_by_code(code, limit=1000)
            if df is None or df.empty:
                logger.info("本地无 %s 的K线数据", code)
                return None

            logger.info("从本地获取 %s 的 %s 条K线", code, len(df))
            df = resample_kline(df, period)
            if len(df) > count:
                df = df.tail(count)
            return df
        except DatabaseUnavailableError:
            raise
        except Exception as e:
            logger.error("获取 %s K线失败: %s", code, e)
            return None

    @staticmethod
    async def auto_update_kline_data_async():
        """异步自动更新K线数据"""
        try:
            update_all = os.getenv('UPDATE_ALL_STOCKS', 'false').lower() == 'true'
            scope = "所有股票" if update_all else "监控股票"

            logger.info("检查K线更新条件（%s）...", scope)
            need, reason = await KlineService.should_auto_update_async()
            if not need:
                logger.info("无需更新: %s", reason)
                return

            logger.info("需要更新: %s，开始更新%s", reason, scope)
            await KlineService.batch_update_kline_async(force_update=False)
            logger.info("%sK线更新完成", scope)
        except Exception as e:
            logger.error("自动更新异常: %s", e)

    @staticmethod
    def auto_update_kline_data():
        """自动更新K线数据（同步包装器）"""
        asyncio.run(KlineService.auto_update_kline_data_async())

    @staticmethod
    async def should_auto_update_async():
        """异步判断是否需要自动更新"""
        try:
            update_all = os.getenv('UPDATE_ALL_STOCKS', 'false').lower() == 'true'

            if update_all:
                all_stocks = await StockListRepository.get_all()
                codes = [KlineService._add_prefix_to_code(s.code) for s in all_stocks]
                if not codes:
                    return False, "没有股票数据"
            else:
                stocks = await MonitorStockRepository.get_enabled()
                if not stocks:
                    return False, "没有启用的监控股票"
                codes = [s.code for s in stocks]

            latest_dates = await KlineRepository.get_latest_dates_batch(codes)
            valid_dates = [date for date in latest_dates.values() if date is not None]

            if not valid_dates:
                return True, "没有历史K线数据，需初始化"

            latest_dt = datetime.strptime(max(valid_dates), "%Y-%m-%d")
            now = datetime.now()
            hours = (now - latest_dt).total_seconds() / 3600

            if hours >= 24:
                return True, f"距离上次更新 {hours:.1f} 小时"

            if 9 <= now.hour <= 14 and latest_dt.date() < now.date():
                return True, "交易时段需更新今日数据"

            return False, f"{hours:.1f} 小时内已更新"
        except Exception as e:
            logger.error("判断更新条件异常: %s", e)
            return False, "判断失败"

    @staticmethod
    def should_auto_update():
        """判断是否需要自动更新（同步包装器）"""
        return asyncio.run(KlineService.should_auto_update_async())
