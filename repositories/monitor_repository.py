import math

from utils.db import DatabaseUnavailableError, get_db_conn
from models.monitor_stock import MonitorStock
from utils.logger import get_logger
from utils.stock_code import normalize_stock_code, stock_code_variants

logger = get_logger('monitor_repository')


def _affected_rows(result: str) -> bool:
    parts = (result or '').split()
    return bool(parts and parts[-1].isdigit() and int(parts[-1]) > 0)


VALID_TIMEFRAMES = {'1d', '2d', '3d'}


def _validate_monitor_fields(name, timeframe, pe_min, pe_max, *, require_all=True):
    cleaned_name = name.strip() if isinstance(name, str) else None
    if require_all:
        if not cleaned_name:
            raise ValueError('股票名称不能为空')
        if len(cleaned_name) > 100:
            raise ValueError('股票名称不能超过 100 个字符')
        if timeframe not in VALID_TIMEFRAMES:
            raise ValueError('时间周期仅支持 1d / 2d / 3d')
        for value, label in ((pe_min, '合理市盈率下限'), (pe_max, '合理市盈率上限')):
            if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0 or value > 10000:
                raise ValueError(f'{label}必须大于 0 且不超过 10000')
        if pe_max <= pe_min:
            raise ValueError('合理市盈率上限必须大于下限')
    else:
        if name is not None:
            if not cleaned_name:
                raise ValueError('股票名称不能为空')
            if len(cleaned_name) > 100:
                raise ValueError('股票名称不能超过 100 个字符')
        if timeframe is not None and timeframe not in VALID_TIMEFRAMES:
            raise ValueError('时间周期仅支持 1d / 2d / 3d')
        for value, label in ((pe_min, '合理市盈率下限'), (pe_max, '合理市盈率上限')):
            if value is not None and (
                not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
                or value > 10000
            ):
                raise ValueError(f'{label}必须大于 0 且不超过 10000')
        if pe_min is not None and pe_max is not None and pe_max <= pe_min:
            raise ValueError('合理市盈率上限必须大于下限')
    return cleaned_name, timeframe, pe_min, pe_max


def _row_to_stock(row) -> MonitorStock:
    return MonitorStock(
        id=row['id'],
        code=row['code'],
        name=row['name'],
        timeframe=row['timeframe'],
        reasonable_pe_min=float(row['reasonable_pe_min']),
        reasonable_pe_max=float(row['reasonable_pe_max']),
        enabled=bool(row['enabled']),
        created_at=row['created_at'],
        updated_at=row['updated_at'],
    )


class MonitorStockRepository:
    """监控股票数据仓储层（异步版本）"""

    @staticmethod
    async def get_all():
        """获取所有监控股票"""
        logger.debug("SQL: SELECT * FROM monitor_stocks ORDER BY code")
        async with get_db_conn() as conn:
            rows = await conn.fetch('SELECT * FROM monitor_stocks ORDER BY code')
            logger.debug(f"SQL: 查询返回 {len(rows)} 条记录")
            return [_row_to_stock(row) for row in rows]

    @staticmethod
    async def get_enabled():
        """获取所有启用的监控股票"""
        logger.debug("SQL: SELECT * FROM monitor_stocks WHERE enabled = TRUE ORDER BY code")
        async with get_db_conn() as conn:
            rows = await conn.fetch('SELECT * FROM monitor_stocks WHERE enabled = TRUE ORDER BY code')
            logger.debug(f"SQL: 查询返回 {len(rows)} 条记录")
            return [_row_to_stock(row) for row in rows]

    @staticmethod
    async def get_by_code(code):
        """根据代码获取监控股票"""
        variants = stock_code_variants(code)
        normalized = variants[0] if variants else code
        logger.debug("SQL: 查询监控股票 %s", normalized)
        async with get_db_conn() as conn:
            row = await conn.fetchrow(
                '''SELECT * FROM monitor_stocks
                   WHERE code = ANY($1)
                   ORDER BY CASE WHEN code = $2 THEN 0 ELSE 1 END
                   LIMIT 1''',
                variants,
                normalized,
            )
            if row:
                logger.debug("SQL: 查询返回 1 条记录")
                return _row_to_stock(row)
            logger.debug("SQL: 查询返回 0 条记录")
            return None

    @staticmethod
    async def add(code, name, timeframe, reasonable_pe_min=15, reasonable_pe_max=20):
        """添加监控股票"""
        normalized_code = normalize_stock_code(code)
        name, timeframe, reasonable_pe_min, reasonable_pe_max = _validate_monitor_fields(
            name, timeframe, reasonable_pe_min, reasonable_pe_max
        )
        logger.info("SQL: 新增监控股票 %s", normalized_code)
        async with get_db_conn() as conn:
            try:
                async with conn.transaction():
                    await conn.execute(
                        '''INSERT INTO stock_list (code, name) VALUES ($1, $2)
                           ON CONFLICT (code) DO NOTHING''',
                        normalized_code, name
                    )
                    await conn.execute(
                        '''INSERT INTO monitor_stocks
                           (code, name, timeframe, reasonable_pe_min, reasonable_pe_max)
                           VALUES ($1, $2, $3, $4, $5)''',
                        normalized_code, name, timeframe, reasonable_pe_min, reasonable_pe_max
                    )
                logger.info("SQL: 插入成功")
                return True, "添加成功"
            except DatabaseUnavailableError:
                raise
            except Exception as e:
                logger.error(f"SQL: 插入失败: {e}")
                text = str(e).lower()
                if 'unique' in text or 'duplicate' in text:
                    return False, "监控股票已存在"
                if 'foreign key' in text:
                    return False, "股票代码未在股票列表中找到，请稍后重试"
                return False, "添加监控股票失败，请稍后重试"

    @staticmethod
    async def update(code, name=None, timeframe=None, reasonable_pe_min=None, reasonable_pe_max=None):
        """更新监控股票（仅更新提供的字段）"""
        name, timeframe, reasonable_pe_min, reasonable_pe_max = _validate_monitor_fields(
            name, timeframe, reasonable_pe_min, reasonable_pe_max, require_all=False
        )
        fields = []
        values = []
        for column, value in (
            ('name', name),
            ('timeframe', timeframe),
            ('reasonable_pe_min', reasonable_pe_min),
            ('reasonable_pe_max', reasonable_pe_max),
        ):
            if value is not None:
                fields.append(column)
                values.append(value)
        if not fields:
            return False

        variants = stock_code_variants(code)
        normalized = variants[0] if variants else code
        assignments = ', '.join(f'{column} = ${index + 1}' for index, column in enumerate(fields))
        assignments += f', updated_at = CURRENT_TIMESTAMP'
        variants_index = len(values) + 1
        logger.info("SQL: 更新监控股票 %s 字段 %s", normalized, ','.join(fields))
        async with get_db_conn() as conn:
            result = await conn.execute(
                f'''UPDATE monitor_stocks SET {assignments}
                    WHERE code = (
                        SELECT code FROM monitor_stocks
                        WHERE code = ANY(${variants_index})
                        ORDER BY CASE WHEN code = ${variants_index + 1} THEN 0 ELSE 1 END
                        LIMIT 1
                    )''',
                *values,
                variants,
                normalized,
            )
            logger.info("SQL: 更新完成: %s", result)
            return _affected_rows(result)

    @staticmethod
    async def delete(code):
        """删除监控股票"""
        variants = stock_code_variants(code)
        normalized = variants[0] if variants else code
        logger.info("SQL: 删除监控股票 %s", normalized)
        async with get_db_conn() as conn:
            result = await conn.execute(
                '''DELETE FROM monitor_stocks
                   WHERE code = (
                       SELECT code FROM monitor_stocks
                       WHERE code = ANY($1)
                       ORDER BY CASE WHEN code = $2 THEN 0 ELSE 1 END
                       LIMIT 1
                   )''',
                variants,
                normalized,
            )
            logger.info("SQL: 删除完成: %s", result)
            return _affected_rows(result)

    @staticmethod
    async def toggle_enabled(code, enabled):
        """启用/禁用监控股票"""
        variants = stock_code_variants(code)
        normalized = variants[0] if variants else code
        logger.info("SQL: 更新监控股票 %s 启用状态为 %s", normalized, bool(enabled))
        async with get_db_conn() as conn:
            result = await conn.execute(
                '''UPDATE monitor_stocks
                   SET enabled = $1, updated_at = CURRENT_TIMESTAMP
                   WHERE code = (
                       SELECT code FROM monitor_stocks
                       WHERE code = ANY($2)
                       ORDER BY CASE WHEN code = $3 THEN 0 ELSE 1 END
                       LIMIT 1
                   )''',
                bool(enabled), variants, normalized
            )
            logger.info("SQL: 更新完成: %s", result)
            return _affected_rows(result)
