# repositories/portfolio_repository.py
import math

from utils.db import DatabaseUnavailableError, get_db_conn
from models.stock import Stock
from utils.logger import get_logger
from utils.stock_code import normalize_stock_code, stock_code_variants

logger = get_logger('portfolio_repository')


def _affected_rows(result: str) -> bool:
    parts = (result or '').split()
    return bool(parts and parts[-1].isdigit() and int(parts[-1]) > 0)


def _validate_holding(code, name, cost_price, shares, *, require_all=True):
    normalized_code = normalize_stock_code(code) if code is not None else None
    cleaned_name = name.strip() if isinstance(name, str) else None
    if require_all:
        if not cleaned_name:
            raise ValueError('股票名称不能为空')
        if len(cleaned_name) > 100:
            raise ValueError('股票名称不能超过 100 个字符')
        if not isinstance(cost_price, (int, float)) or not math.isfinite(cost_price) or cost_price <= 0:
            raise ValueError('成本价必须大于 0')
        if not isinstance(shares, int) or isinstance(shares, bool) or shares <= 0 or shares > 1000000000000:
            raise ValueError('持仓股数必须为正整数且不超过 1000000000000')
    else:
        if name is not None:
            if not cleaned_name:
                raise ValueError('股票名称不能为空')
            if len(cleaned_name) > 100:
                raise ValueError('股票名称不能超过 100 个字符')
        if cost_price is not None and (not isinstance(cost_price, (int, float)) or not math.isfinite(cost_price) or cost_price <= 0):
            raise ValueError('成本价必须大于 0')
        if shares is not None and (not isinstance(shares, int) or isinstance(shares, bool) or shares <= 0 or shares > 1000000000000):
            raise ValueError('持仓股数必须为正整数且不超过 1000000000000')
    return normalized_code, cleaned_name, cost_price, shares


class StockRepository:
    """股票持仓数据仓储层（异步版本）"""

    @staticmethod
    async def get_all():
        """获取所有股票"""
        logger.info("SQL: 查询全部持仓股票")
        async with get_db_conn() as conn:
            rows = await conn.fetch('SELECT id, code, name, cost_price, shares FROM portfolio ORDER BY code')
            logger.info(f"SQL: 查询返回 {len(rows)} 条记录")
            return [
                Stock(id=row['id'], code=row['code'], name=row['name'], cost_price=float(row['cost_price']), shares=row['shares'])
                for row in rows
            ]

    @staticmethod
    async def get_by_code(code):
        """根据代码获取单只股票"""
        variants = stock_code_variants(code)
        normalized = variants[0] if variants else code
        logger.info("SQL: 查询单只持仓股票 %s", normalized)
        async with get_db_conn() as conn:
            row = await conn.fetchrow(
                '''SELECT id, code, name, cost_price, shares FROM portfolio
                   WHERE code = ANY($1)
                   ORDER BY CASE WHEN code = $2 THEN 0 ELSE 1 END
                   LIMIT 1''',
                variants,
                normalized,
            )
            if row:
                logger.info("SQL: 查询返回 1 条记录")
                return Stock(id=row['id'], code=row['code'], name=row['name'], cost_price=float(row['cost_price']), shares=row['shares'])
            logger.info("SQL: 查询返回 0 条记录")
            return None

    @staticmethod
    async def add(code, name, cost_price, shares):
        """添加股票"""
        normalized_code, name, cost_price, shares = _validate_holding(code, name, cost_price, shares)
        logger.info("SQL: 新增持仓股票 %s", normalized_code)
        async with get_db_conn() as conn:
            try:
                async with conn.transaction():
                    await conn.execute(
                        '''INSERT INTO stock_list (code, name) VALUES ($1, $2)
                           ON CONFLICT (code) DO NOTHING''',
                        normalized_code, name
                    )
                    await conn.execute(
                        'INSERT INTO portfolio (code, name, cost_price, shares) VALUES ($1, $2, $3, $4)',
                        normalized_code, name, cost_price, shares
                    )
                logger.info("SQL: 插入成功")
                return True, "添加成功"
            except DatabaseUnavailableError:
                raise
            except Exception as e:
                logger.error(f"SQL: 插入失败: {e}")
                text = str(e).lower()
                if 'unique' in text or 'duplicate' in text:
                    return False, "股票代码已存在"
                if 'foreign key' in text:
                    return False, "股票代码未在股票列表中找到，请稍后重试"
                return False, "添加持仓失败，请稍后重试"

    @staticmethod
    async def update(code, name=None, cost_price=None, shares=None):
        """更新股票（仅更新提供的字段）"""
        code, name, cost_price, shares = _validate_holding(
            code, name, cost_price, shares, require_all=False
        )
        fields = []
        values = []
        for column, value in (('name', name), ('cost_price', cost_price), ('shares', shares)):
            if value is not None:
                fields.append(column)
                values.append(value)
        if not fields:
            return False

        variants = stock_code_variants(code)
        assignments = ', '.join(f'{column} = ${index + 1}' for index, column in enumerate(fields))
        variants_index = len(values) + 1
        normalized = variants[0] if variants else code
        params = [*values, variants, normalized]
        logger.info("SQL: 更新持仓股票 %s 字段 %s", normalized, ','.join(fields))
        async with get_db_conn() as conn:
            result = await conn.execute(
                f'''UPDATE portfolio SET {assignments}
                    WHERE code = ANY(${variants_index})
                    AND code = (
                        SELECT code FROM portfolio
                        WHERE code = ANY(${variants_index})
                        ORDER BY CASE WHEN code = ${variants_index + 1} THEN 0 ELSE 1 END
                        LIMIT 1
                    )''',
                *params,
            )
            logger.info("SQL: 更新完成: %s", result)
            return _affected_rows(result)

    @staticmethod
    async def delete(code):
        """删除股票"""
        variants = stock_code_variants(code)
        logger.info("SQL: 删除持仓股票 %s", variants[0] if variants else code)
        async with get_db_conn() as conn:
            result = await conn.execute(
                '''DELETE FROM portfolio
                   WHERE code = (
                       SELECT code FROM portfolio
                       WHERE code = ANY($1)
                       ORDER BY CASE WHEN code = $2 THEN 0 ELSE 1 END
                       LIMIT 1
                   )''',
                variants,
                variants[0] if variants else code,
            )
            logger.info("SQL: 删除完成: %s", result)
            return _affected_rows(result)
