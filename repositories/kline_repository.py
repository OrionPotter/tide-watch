import math
from datetime import date, datetime, timedelta

import pandas as pd

from utils.db import DatabaseUnavailableError, get_db_conn
from utils.logger import get_logger
from utils.stock_code import stock_code_variants, try_normalize_stock_code

logger = get_logger('kline_repository')


def _format_date(value) -> str:
    if hasattr(value, 'strftime'):
        return value.strftime('%Y-%m-%d')
    return str(value)[:10]


def _to_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if hasattr(value, 'strftime'):
        return value.date() if hasattr(value, 'date') else value
    return datetime.strptime(str(value).strip()[:10], '%Y-%m-%d').date()


def _to_float(value, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        if pd.isna(value):
            return default
    except (TypeError, ValueError):
        pass
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def _to_int(value, default: int = 0) -> int:
    result = _to_float(value, float(default))
    return int(result)


def _build_rows(records) -> pd.DataFrame | None:
    if not records:
        return None
    df = pd.DataFrame(records)
    df.columns = ['日期', '开盘', '收盘', '最高', '最低', 'volume', 'amount']
    df['日期'] = df['日期'].map(_format_date)
    for column in ('开盘', '收盘', '最高', '最低', 'volume', 'amount'):
        df[column] = pd.to_numeric(df[column], errors='coerce').astype(float)
    return df.iloc[::-1]


class KlineRepository:
    """K线数据仓储层（异步版本）"""

    @staticmethod
    async def save_batch(code, kline_data):
        """批量保存K线数据"""
        canonical = try_normalize_stock_code(code)
        logger.info(f"SQL: 批量插入/更新 {canonical} 的 K线数据，数据量: {len(kline_data)}")
        async with get_db_conn() as conn:
            try:
                insert_data = [
                    (canonical, _to_date(row['日期']),
                     _to_float(row['开盘']), _to_float(row['收盘']),
                     _to_float(row['最高']), _to_float(row['最低']),
                     _to_int(row.get('volume', 0)), _to_float(row.get('amount', 0)))
                    for _, row in kline_data.iterrows()
                ]
                await conn.executemany(
                    '''INSERT INTO stock_kline_data
                       (code, date, open, close, high, low, volume, amount, updated_at)
                       VALUES ($1, $2, $3, $4, $5, $6, $7, $8, CURRENT_TIMESTAMP)
                       ON CONFLICT (code, date) DO UPDATE
                       SET open = EXCLUDED.open, close = EXCLUDED.close, high = EXCLUDED.high,
                           low = EXCLUDED.low, volume = EXCLUDED.volume, amount = EXCLUDED.amount,
                           updated_at = CURRENT_TIMESTAMP''',
                    insert_data
                )
                logger.info("SQL: 批量插入/更新成功")
                return True, len(insert_data)
            except DatabaseUnavailableError:
                raise
            except Exception as e:
                logger.error(f"SQL: 批量插入/更新失败: {e}")
                return False, "保存K线失败"

    @staticmethod
    async def save_all_batch(kline_data_dict):
        """批量保存多只股票的K线数据"""
        if not kline_data_dict:
            return 0, 0, 0

        logger.info(f"SQL: 批量保存 {len(kline_data_dict)} 只股票的K线数据")

        async with get_db_conn() as conn:
            try:
                all_insert_data = []
                total_records = 0
                saved_keys = set()

                for code, df in kline_data_dict.items():
                    if df is None or df.empty:
                        continue
                    canonical = try_normalize_stock_code(code)
                    insert_data = [
                        (canonical, _to_date(row['日期']),
                         _to_float(row['开盘']), _to_float(row['收盘']),
                         _to_float(row['最高']), _to_float(row['最低']),
                         _to_int(row.get('volume', 0)), _to_float(row.get('amount', 0)))
                        for _, row in df.iterrows()
                    ]
                    if not insert_data:
                        continue
                    all_insert_data.extend(insert_data)
                    total_records += len(insert_data)
                    saved_keys.add(canonical)

                if not all_insert_data:
                    return 0, len(kline_data_dict), 0

                await conn.executemany(
                    '''INSERT INTO stock_kline_data
                       (code, date, open, close, high, low, volume, amount, updated_at)
                       VALUES ($1, $2, $3, $4, $5, $6, $7, $8, CURRENT_TIMESTAMP)
                       ON CONFLICT (code, date) DO UPDATE
                       SET open = EXCLUDED.open, close = EXCLUDED.close, high = EXCLUDED.high,
                           low = EXCLUDED.low, volume = EXCLUDED.volume, amount = EXCLUDED.amount,
                           updated_at = CURRENT_TIMESTAMP''',
                    all_insert_data
                )
                logger.info(f"SQL: 批量保存成功，{len(saved_keys)} 只股票，{total_records} 条记录")
                return len(saved_keys), len(kline_data_dict), total_records
            except DatabaseUnavailableError:
                raise
            except Exception as e:
                logger.error(f"SQL: 批量保存失败: {e}")
                raise

    @staticmethod
    async def get_batch_by_codes(codes, limit=250):
        """批量获取多只股票的K线数据"""
        if not codes:
            return {}

        logger.info(f"SQL: 批量查询 {len(codes)} 只股票的K线数据，每只最多 {limit} 条")

        variants_map = {code: stock_code_variants(code) for code in codes}
        canonical_map = {code: variants_map[code][0] for code in codes}
        all_variants = list(dict.fromkeys(
            variant for variants in variants_map.values() for variant in variants
        ))
        owners: dict[str, list[str]] = {}
        for code, variants in variants_map.items():
            for variant in variants:
                owners.setdefault(variant, []).append(code)

        async with get_db_conn() as conn:
            rows = await conn.fetch(
                '''SELECT code, date, open, close, high, low, volume, amount
                   FROM (
                       SELECT code, date, open, close, high, low, volume, amount,
                              ROW_NUMBER() OVER (PARTITION BY code ORDER BY date DESC) AS rn
                       FROM stock_kline_data
                       WHERE code = ANY($1)
                   ) ranked
                   WHERE rn <= $2
                   ORDER BY date DESC''',
                all_variants,
                limit,
            )

            logger.info(f"SQL: 批量查询返回 {len(rows)} 条记录")

            per_code: dict[str, dict[str, tuple[str, dict]]] = {code: {} for code in codes}
            for row in rows:
                actual_code = row['code']
                day = _format_date(row['date'])
                record = {
                    'date': day,
                    'open': _to_float(row['open']),
                    'close': _to_float(row['close']),
                    'high': _to_float(row['high']),
                    'low': _to_float(row['low']),
                    'volume': _to_int(row['volume']),
                    'amount': _to_float(row['amount']),
                }
                for original_code in owners.get(actual_code, []):
                    existing = per_code[original_code].get(day)
                    canonical = canonical_map[original_code]
                    if existing is None or (actual_code == canonical and existing[0] != canonical):
                        per_code[original_code][day] = (actual_code, record)

        result = {}
        for code in codes:
            dated = per_code[code]
            if dated:
                ordered_dates = sorted(dated.keys(), reverse=True)[:limit]
                records = [dated[day][1] for day in ordered_dates]
                result[code] = _build_rows(records)
            else:
                result[code] = None
        return result

    @staticmethod
    async def get_by_code(code, limit=250):
        """获取K线数据（返回DataFrame）"""
        variants = stock_code_variants(code)
        canonical = variants[0] if variants else code
        logger.debug("SQL: 查询 %s 最近 %s 条K线", canonical, limit)
        async with get_db_conn() as conn:
            rows = await conn.fetch(
                '''SELECT date, open, close, high, low, volume, amount
                   FROM (
                       SELECT DISTINCT ON (date) code, date, open, close, high, low, volume, amount
                       FROM stock_kline_data
                       WHERE code = ANY($1)
                       ORDER BY date DESC, CASE WHEN code = $2 THEN 0 ELSE 1 END
                   ) deduped
                   ORDER BY date DESC
                   LIMIT $3''',
                variants,
                canonical,
                limit,
            )
            logger.debug(f"SQL: 查询返回 {len(rows)} 条记录")
            if rows:
                return _build_rows([dict(row) for row in rows])
            return None

    @staticmethod
    async def get_kline_objects(code, limit=250):
        """获取K线数据（返回KlineData对象列表）"""
        variants = stock_code_variants(code)
        canonical = variants[0] if variants else code
        async with get_db_conn() as conn:
            rows = await conn.fetch(
                '''SELECT id, code, date, open, close, high, low, volume, amount, created_at, updated_at
                   FROM stock_kline_data
                   WHERE code = (
                       SELECT code FROM stock_kline_data
                       WHERE code = ANY($1)
                       ORDER BY CASE WHEN code = $2 THEN 0 ELSE 1 END
                       LIMIT 1
                   )
                   ORDER BY date DESC LIMIT $3''',
                variants,
                canonical,
                limit,
            )

            if rows:
                from models.kline_data import KlineData
                return [
                    KlineData(
                        id=row['id'],
                        code=row['code'],
                        date=_format_date(row['date']),
                        open=_to_float(row['open']),
                        close=_to_float(row['close']),
                        high=_to_float(row['high']),
                        low=_to_float(row['low']),
                        volume=_to_int(row['volume']),
                        amount=_to_float(row['amount']),
                        created_at=row['created_at'],
                        updated_at=row['updated_at']
                    )
                    for row in rows[::-1]
                ]
            return None

    @staticmethod
    async def get_latest_date(code):
        """获取最新K线日期"""
        variants = stock_code_variants(code)
        logger.debug("SQL: 查询 %s 最新K线日期", variants[0] if variants else code)
        async with get_db_conn() as conn:
            result = await conn.fetchval(
                'SELECT MAX(date) FROM stock_kline_data WHERE code = ANY($1)',
                variants,
            )
            logger.debug(f"SQL: 查询返回最新日期: {result}")
            return _format_date(result) if result is not None else None

    @staticmethod
    async def get_latest_dates_batch(codes):
        """批量获取多只股票的最新K线日期"""
        if not codes:
            return {}

        logger.debug(f"SQL: 批量查询 {len(codes)} 只股票的最新日期")
        variants_map = {code: stock_code_variants(code) for code in codes}
        all_variants = list(dict.fromkeys(
            variant for variants in variants_map.values() for variant in variants
        ))

        async with get_db_conn() as conn:
            results = await conn.fetch(
                '''SELECT code, MAX(date) as max_date
                   FROM stock_kline_data
                   WHERE code = ANY($1)
                   GROUP BY code''',
                all_variants,
            )

        actual_dates = {row['code']: row['max_date'] for row in results if row['max_date'] is not None}
        latest_dates = {}
        for code in codes:
            dates = [actual_dates[variant] for variant in variants_map[code] if variant in actual_dates]
            latest_dates[code] = _format_date(max(dates)) if dates else None

        logger.debug(f"SQL: 批量查询完成，返回 {len([v for v in latest_dates.values() if v is not None])} 条有效记录")
        return latest_dates

    @staticmethod
    async def get_need_update(days=1):
        """获取需要更新K线的股票"""
        from repositories.monitor_repository import MonitorStockRepository
        stocks = await MonitorStockRepository.get_enabled()
        codes = [s.code for s in stocks]

        if not codes:
            return []

        now = datetime.now()
        weekday = now.weekday()
        if weekday == 5:
            latest_trade_date = (now - timedelta(days=1)).strftime('%Y-%m-%d')
        elif weekday == 6:
            latest_trade_date = (now - timedelta(days=2)).strftime('%Y-%m-%d')
        else:
            latest_trade_date = now.strftime('%Y-%m-%d')

        latest_dates_dict = await KlineRepository.get_latest_dates_batch(codes)

        need_update = []
        need_update_details = []
        for code in codes:
            latest = latest_dates_dict.get(code)
            if latest != latest_trade_date:
                need_update.append(code)
                need_update_details.append(f"{code}(最新:{latest}, 最近交易日:{latest_trade_date})")

        logger.info(f"SQL: 筛选出 {len(need_update)} 只股票需要更新，详情: {need_update_details[:5]}...")
        return need_update

    @staticmethod
    async def has_updated_today():
        """检查今天是否已更新"""
        async with get_db_conn() as conn:
            today = datetime.now().date()
            result = await conn.fetchval(
                "SELECT status FROM kline_update_log WHERE update_date = $1 AND status = 'success'",
                today
            )
            return result is not None

    @staticmethod
    async def record_update(success_count, total_count, status='success'):
        """记录更新日志"""
        async with get_db_conn() as conn:
            today = datetime.now().date()
            try:
                await conn.execute(
                    '''INSERT INTO kline_update_log
                       (update_date, success_count, total_count, status, created_at, updated_at)
                       VALUES ($1, $2, $3, $4, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                       ON CONFLICT (update_date) DO UPDATE
                       SET success_count = EXCLUDED.success_count,
                           total_count = EXCLUDED.total_count,
                           status = EXCLUDED.status,
                           updated_at = CURRENT_TIMESTAMP''',
                    today, success_count, total_count, status
                )
                return True
            except DatabaseUnavailableError:
                raise
            except Exception as e:
                logger.error(f"记录更新日志失败: {e}")
                return False

    @staticmethod
    async def get_last_update_info():
        """获取最近一次更新信息"""
        async with get_db_conn() as conn:
            row = await conn.fetchrow(
                '''SELECT update_date, success_count, total_count, status, created_at
                   FROM kline_update_log
                   ORDER BY update_date DESC LIMIT 1'''
            )
            return row

    @staticmethod
    async def export_kline_data(code, start_date=None, end_date=None):
        """获取K线数据用于导出"""
        variants = stock_code_variants(code)
        canonical = variants[0] if variants else code
        conditions = ['code = ANY($1)']
        params = [variants]
        if start_date:
            params.append(_to_date(start_date))
            conditions.append(f'date >= ${len(params)}')
        if end_date:
            params.append(_to_date(end_date))
            conditions.append(f'date <= ${len(params)}')
        params.append(canonical)
        priority_index = len(params)
        where_clause = ' AND '.join(conditions)

        async with get_db_conn() as conn:
            rows = await conn.fetch(
                f'''SELECT date, open, close, high, low, volume, amount
                    FROM stock_kline_data
                    WHERE {where_clause}
                    ORDER BY date ASC, CASE WHEN code = ${priority_index} THEN 0 ELSE 1 END''',
                *params,
            )

            if not rows:
                return None
            seen_dates = {}
            ordered_dates = []
            for row in rows:
                day = _format_date(row['date'])
                if day not in seen_dates:
                    seen_dates[day] = {
                        '日期': day,
                        '开盘': _to_float(row['open']),
                        '收盘': _to_float(row['close']),
                        '最高': _to_float(row['high']),
                        '最低': _to_float(row['low']),
                        '成交量': _to_int(row['volume']),
                        '成交额': _to_float(row['amount']),
                    }
                    ordered_dates.append(day)
            data = [seen_dates[day] for day in ordered_dates]
            df = pd.DataFrame(data)
            return df
