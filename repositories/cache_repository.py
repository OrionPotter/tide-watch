# repositories/cache_repository.py
from decimal import Decimal

from utils.db import DatabaseUnavailableError, get_db_conn
from utils.logger import get_logger

logger = get_logger('cache_repository')


class MonitorDataCacheRepository:
    """监控数据缓存仓储层（异步版本）"""

    @staticmethod
    def convert_value(val):
        """转换 numpy/Decimal 类型为 Python 原生类型"""
        if val is None:
            return None
        if isinstance(val, Decimal):
            return float(val)
        if hasattr(val, 'item'):
            val = val.item()
        return float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else val

    @staticmethod
    async def save_batch(cache_data_list):
        """批量保存或更新监控缓存数据"""
        if not cache_data_list:
            return True

        logger.info(f"SQL: 批量插入/更新 {len(cache_data_list)} 条缓存数据")

        async with get_db_conn() as conn:
            try:
                all_values = []
                for data in cache_data_list:
                    all_values.append((
                        data['code'],
                        data['timeframe'],
                        MonitorDataCacheRepository.convert_value(data['current_price']),
                        MonitorDataCacheRepository.convert_value(data['ema144']),
                        MonitorDataCacheRepository.convert_value(data['ema188']),
                        MonitorDataCacheRepository.convert_value(data['ema5']),
                        MonitorDataCacheRepository.convert_value(data['ema10']),
                        MonitorDataCacheRepository.convert_value(data['ema20']),
                        MonitorDataCacheRepository.convert_value(data['ema30']),
                        MonitorDataCacheRepository.convert_value(data['ema60']),
                        MonitorDataCacheRepository.convert_value(data['ema7']),
                        MonitorDataCacheRepository.convert_value(data['ema21']),
                        MonitorDataCacheRepository.convert_value(data['ema42']),
                        MonitorDataCacheRepository.convert_value(data['eps_forecast'])
                    ))

                await conn.executemany(
                    '''INSERT INTO monitor_data_cache
                       (code, timeframe, current_price, ema144, ema188, ema5, ema10, ema20,
                        ema30, ema60, ema7, ema21, ema42, eps_forecast, refreshed_at)
                       VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, CURRENT_TIMESTAMP)
                       ON CONFLICT (code, timeframe) DO UPDATE
                       SET current_price = EXCLUDED.current_price,
                           ema144 = EXCLUDED.ema144,
                           ema188 = EXCLUDED.ema188,
                           ema5 = EXCLUDED.ema5,
                           ema10 = EXCLUDED.ema10,
                           ema20 = EXCLUDED.ema20,
                           ema30 = EXCLUDED.ema30,
                           ema60 = EXCLUDED.ema60,
                           ema7 = EXCLUDED.ema7,
                           ema21 = EXCLUDED.ema21,
                           ema42 = EXCLUDED.ema42,
                           eps_forecast = EXCLUDED.eps_forecast,
                           refreshed_at = CURRENT_TIMESTAMP''',
                    all_values
                )
                logger.info(f"SQL: 批量保存成功，{len(cache_data_list)} 条记录")
                return True
            except DatabaseUnavailableError:
                raise
            except Exception as e:
                logger.error(f"SQL: 批量保存失败: {e}")
                return False

    @staticmethod
    async def save(code, timeframe, current_price, ema144, ema188,
             ema5=None, ema10=None, ema20=None, ema30=None, ema60=None,
             ema7=None, ema21=None, ema42=None, eps_forecast=None):
        """保存或更新监控缓存数据（单条，用于向后兼容）"""
        cache_data = {
            'code': code,
            'timeframe': timeframe,
            'current_price': current_price,
            'ema144': ema144,
            'ema188': ema188,
            'ema5': ema5,
            'ema10': ema10,
            'ema20': ema20,
            'ema30': ema30,
            'ema60': ema60,
            'ema7': ema7,
            'ema21': ema21,
            'ema42': ema42,
            'eps_forecast': eps_forecast
        }
        return await MonitorDataCacheRepository.save_batch([cache_data])

    @staticmethod
    async def get_batch_by_code_and_timeframe(code_timeframe_pairs, max_age_minutes=5):
        """批量获取缓存数据，max_age_minutes 为 None 时不过期过滤"""
        if not code_timeframe_pairs:
            return {}

        logger.info(f"SQL: 批量查询 {len(code_timeframe_pairs)} 条缓存数据")
        from models.monitor_data_cache import MonitorDataCache

        async with get_db_conn() as conn:
            requested_pairs = list(dict.fromkeys(code_timeframe_pairs))
            codes = [pair[0] for pair in requested_pairs]
            timeframes = [pair[1] for pair in requested_pairs]

            sql = '''SELECT id, code, timeframe, current_price, ema144, ema188,
                          ema5, ema10, ema20, ema30, ema60, ema7, ema21, ema42, eps_forecast, refreshed_at
                   FROM monitor_data_cache
                   WHERE (code, timeframe) IN (
                       SELECT code, timeframe
                       FROM UNNEST($1::text[], $2::text[]) AS requested(code, timeframe)
                   )'''
            if max_age_minutes is None:
                rows = await conn.fetch(
                    sql + ' ORDER BY code, timeframe, refreshed_at DESC',
                    codes, timeframes
                )
            else:
                rows = await conn.fetch(
                    sql + ''' AND refreshed_at >= CURRENT_TIMESTAMP - make_interval(mins => $3::int)
                   ORDER BY code, timeframe, refreshed_at DESC''',
                    codes, timeframes, max_age_minutes
                )

            logger.info(f"SQL: 批量查询返回 {len(rows)} 条记录")

            result = {}
            for row in rows:
                key = (row['code'], row['timeframe'])
                if key in result:
                    continue
                result[key] = MonitorDataCache(
                    id=row['id'],
                    code=row['code'],
                    timeframe=row['timeframe'],
                    current_price=MonitorDataCacheRepository.convert_value(row['current_price']),
                    ema144=MonitorDataCacheRepository.convert_value(row['ema144']),
                    ema188=MonitorDataCacheRepository.convert_value(row['ema188']),
                    ema5=MonitorDataCacheRepository.convert_value(row['ema5']),
                    ema10=MonitorDataCacheRepository.convert_value(row['ema10']),
                    ema20=MonitorDataCacheRepository.convert_value(row['ema20']),
                    ema30=MonitorDataCacheRepository.convert_value(row['ema30']),
                    ema60=MonitorDataCacheRepository.convert_value(row['ema60']),
                    ema7=MonitorDataCacheRepository.convert_value(row['ema7']),
                    ema21=MonitorDataCacheRepository.convert_value(row['ema21']),
                    ema42=MonitorDataCacheRepository.convert_value(row['ema42']),
                    eps_forecast=MonitorDataCacheRepository.convert_value(row['eps_forecast']),
                    refreshed_at=row['refreshed_at']
                )

            return result

    @staticmethod
    async def get_by_code_and_timeframe(code, timeframe, max_age_minutes=5):
        """获取缓存数据（单条，用于向后兼容）"""
        result = await MonitorDataCacheRepository.get_batch_by_code_and_timeframe(
            [(code, timeframe)], max_age_minutes
        )
        return result.get((code, timeframe))

    @staticmethod
    async def clean_old_data(hours=1):
        """清理过期数据"""
        async with get_db_conn() as conn:
            result = await conn.execute(
                "DELETE FROM monitor_data_cache WHERE refreshed_at < NOW() - INTERVAL '1 hour' * $1",
                hours
            )
            return int(result.split()[-1])

    @staticmethod
    async def clear_all():
        """清空监控缓存，供 K 线更新完成后调用"""
        async with get_db_conn() as conn:
            return await conn.execute('DELETE FROM monitor_data_cache')
