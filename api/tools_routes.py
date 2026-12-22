from io import BytesIO
from datetime import datetime
import math
import re
from urllib.parse import quote

import pandas as pd
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from schemas.tools import CalculateCostRequest, ExportKlineRequest
from utils.api_helpers import INTERNAL_ERROR_MESSAGE, success_response
from utils.db import DatabaseUnavailableError
from utils.logger import get_logger

logger = get_logger('tools_routes')

tools_router = APIRouter()

NUMERIC_PRICE_COLUMNS = ['开盘', '收盘', '最高', '最低']
_DATE_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SAFE_FILENAME_PATTERN = re.compile(r'[^A-Za-z0-9._-]+')


def _validate_export_date(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not _DATE_PATTERN.fullmatch(cleaned):
        raise HTTPException(status_code=400, detail=f'{field_name} 格式应为 YYYY-MM-DD')
    try:
        datetime.strptime(cleaned, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail=f'{field_name} 不是有效日期')
    return cleaned


@tools_router.post('/calculate-cost')
def calculate_cost(data: CalculateCostRequest):
    try:
        if not data.positions:
            raise HTTPException(status_code=400, detail='请提供买入记录')

        total_shares = 0
        total_cost = 0.0
        for position in data.positions:
            if not math.isfinite(position.price) or position.price <= 0 or position.shares <= 0:
                raise HTTPException(status_code=400, detail='价格和股数必须大于0')
            total_shares += position.shares
            total_cost += position.price * position.shares

        if total_shares == 0:
            raise HTTPException(status_code=400, detail='总持仓数不能为0')
        if not math.isfinite(total_cost):
            raise HTTPException(status_code=400, detail='输入数值超出范围')

        return success_response(
            data={
                'total_shares': total_shares,
                'average_cost': round(total_cost / total_shares, 2),
                'total_cost': round(total_cost, 2),
            }
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f'POST /api/tools/calculate-cost failed: {exc}')
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@tools_router.get('/export-kline/stocks')
async def get_export_stocks():
    logger.info('GET /api/tools/export-kline/stocks')
    try:
        from repositories.kline_repository import KlineRepository
        from repositories.monitor_repository import MonitorStockRepository

        stocks = await MonitorStockRepository.get_enabled()
        latest_dates = {}
        if stocks:
            latest_dates = await KlineRepository.get_latest_dates_batch([stock.code for stock in stocks])
        result = [
            {
                'code': stock.code,
                'name': stock.name,
                'latest_date': latest_dates.get(stock.code),
            }
            for stock in stocks
        ]

        return success_response(data=result, clean_nan=True)
    except DatabaseUnavailableError:
        raise
    except Exception as exc:
        logger.error(f'GET /api/tools/export-kline/stocks failed: {exc}')
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@tools_router.get('/portfolio-stocks')
async def get_portfolio_stocks():
    logger.info('GET /api/tools/portfolio-stocks')
    try:
        from repositories.portfolio_repository import StockRepository

        stocks = await StockRepository.get_all()
        data = [
            {
                'code': stock.code,
                'name': stock.name,
                'cost_price': round(float(stock.cost_price), 2),
                'shares': stock.shares,
            }
            for stock in stocks
        ]
        return success_response(data=data, clean_nan=True)
    except DatabaseUnavailableError:
        raise
    except Exception as exc:
        logger.error(f'GET /api/tools/portfolio-stocks failed: {exc}')
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@tools_router.post('/export-kline')
async def export_kline(data: ExportKlineRequest):
    logger.info(f'POST /api/tools/export-kline {data.code} {data.format}')
    try:
        if not data.code:
            raise HTTPException(status_code=400, detail='请选择股票')
        if data.format not in {'csv', 'excel'}:
            raise HTTPException(status_code=400, detail='不支持的导出格式')
        start_date = _validate_export_date(data.start_date, '开始日期')
        end_date = _validate_export_date(data.end_date, '结束日期')
        if start_date and end_date and start_date > end_date:
            raise HTTPException(status_code=400, detail='开始日期不能晚于结束日期')

        from repositories.kline_repository import KlineRepository
        from repositories.monitor_repository import MonitorStockRepository

        stock = await MonitorStockRepository.get_by_code(data.code)
        stock_name = stock.name if stock else data.code
        logger.info(f'export kline for {stock_name} ({data.code})')

        dataframe = await KlineRepository.export_kline_data(data.code, start_date, end_date)
        if dataframe is None or dataframe.empty:
            raise HTTPException(status_code=400, detail='没有可导出的数据')

        for column in NUMERIC_PRICE_COLUMNS:
            if column in dataframe.columns:
                dataframe[column] = dataframe[column].round(2)

        filename = _build_export_filename(data.code, data.format, start_date, end_date)
        if data.format == 'csv':
            return _stream_csv(dataframe, filename)
        return _stream_excel(dataframe, filename)
    except HTTPException:
        raise
    except DatabaseUnavailableError:
        raise
    except Exception as exc:
        logger.error(f'POST /api/tools/export-kline failed: {exc}')
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


def _sanitize_filename_part(value: str) -> str:
    cleaned = _SAFE_FILENAME_PATTERN.sub('_', value).strip('._')
    return cleaned or 'kline'


def _build_export_filename(code: str, format_type: str, start_date: str | None, end_date: str | None) -> str:
    suffix = 'csv' if format_type == 'csv' else 'xlsx'
    safe_code = _sanitize_filename_part(code)
    date_parts = [_sanitize_filename_part(part) for part in (start_date, end_date) if part]
    return f"{safe_code}-{'-'.join(date_parts)}.{suffix}" if date_parts else f'{safe_code}.{suffix}'


def _content_disposition(filename: str) -> str:
    ascii_fallback = filename.encode('ascii', 'ignore').decode('ascii') or 'kline-export'
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


def _stream_csv(dataframe: pd.DataFrame, filename: str) -> StreamingResponse:
    output = BytesIO()
    dataframe.to_csv(output, index=False, encoding='utf-8-sig')
    output.seek(0)
    response = StreamingResponse(output, media_type='text/csv')
    response.headers['Content-Disposition'] = _content_disposition(filename)
    return response


def _stream_excel(dataframe: pd.DataFrame, filename: str) -> StreamingResponse:
    output = BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        dataframe.to_excel(writer, index=False, sheet_name='K线数据')
    output.seek(0)
    response = StreamingResponse(
        output,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response.headers['Content-Disposition'] = _content_disposition(filename)
    return response
