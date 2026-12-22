import threading
import time

from api.route_helpers import bool_status_response
from fastapi import APIRouter, HTTPException, Request
from schemas.monitor import MonitorStockCreate, MonitorStockUpdate, ToggleStock, UpdateKline
from services.monitor_service import MonitorService
from services.background_task_service import create_task
from utils.api_helpers import INTERNAL_ERROR_MESSAGE, current_timestamp, success_response
from utils.db import DatabaseUnavailableError
from utils.logger import get_logger

logger = get_logger('monitor_routes')

monitor_router = APIRouter()

_monitor_cache = {
    'data': None,
    'timestamp': None,
    'lock': threading.Lock(),
}
_CACHE_TTL = 60


def clear_monitor_cache():
    with _monitor_cache['lock']:
        _monitor_cache['data'] = None
        _monitor_cache['timestamp'] = None


@monitor_router.get('')
async def get_monitor(refresh: bool = False):
    logger.info('GET /api/monitor')
    try:
        current_time = time.time()
        if not refresh:
            with _monitor_cache['lock']:
                if (
                    _monitor_cache['data'] is not None
                    and _monitor_cache['timestamp'] is not None
                    and current_time - _monitor_cache['timestamp'] < _CACHE_TTL
                ):
                    return _monitor_cache['data']

        stocks = await MonitorService.get_enriched_monitor_data(refresh=refresh)
        result = success_response(timestamp=current_timestamp(), stocks=stocks, clean_nan=True)
        with _monitor_cache['lock']:
            _monitor_cache['data'] = result
            _monitor_cache['timestamp'] = time.time()
        return result
    except DatabaseUnavailableError:
        raise
    except Exception as exc:
        logger.error(f'GET /api/monitor failed: {exc}')
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@monitor_router.get('/stocks')
async def list_monitor_stocks():
    try:
        stocks = await MonitorService.get_all_monitor_stocks()
        return success_response(data=stocks)
    except DatabaseUnavailableError:
        raise
    except Exception as exc:
        logger.error(f'GET /api/monitor/stocks failed: {exc}')
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@monitor_router.post('/stocks')
async def create_monitor_stock(data: MonitorStockCreate):
    try:
        success, msg = await MonitorService.create_monitor_stock(
            data.code,
            data.name,
            data.timeframe,
            data.reasonable_pe_min,
            data.reasonable_pe_max,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return bool_status_response(success, msg, msg)


@monitor_router.put('/stocks/{code}')
async def update_monitor_stock(code: str, data: MonitorStockUpdate):
    updates = data.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail='请提供要更新的字段')
    if any(value is None for value in updates.values()):
        raise HTTPException(status_code=400, detail='更新的字段不能为空')
    try:
        success, msg = await MonitorService.update_monitor_stock(
            code,
            name=updates.get('name'),
            timeframe=updates.get('timeframe'),
            pe_min=updates.get('reasonable_pe_min'),
            pe_max=updates.get('reasonable_pe_max'),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return bool_status_response(success, msg, msg)


@monitor_router.delete('/stocks/{code}')
async def delete_monitor_stock(code: str):
    success, msg = await MonitorService.delete_monitor_stock(code)
    return bool_status_response(success, msg, msg)


@monitor_router.post('/stocks/{code}/toggle')
async def toggle_monitor_stock(code: str, data: ToggleStock):
    success, msg = await MonitorService.toggle_monitor_stock(code, data.enabled)
    return bool_status_response(success, msg, msg)


@monitor_router.get('/update-kline/status')
async def get_update_kline_status():
    from services.kline_service import KlineService
    return success_response(data=KlineService.get_update_status())


@monitor_router.post('/update-kline')
async def update_kline(request: Request, data: UpdateKline):
    try:
        from services.kline_service import KlineService

        if KlineService.get_update_status().get('running'):
            return success_response(message='K线更新任务正在运行')

        app = request.app

        async def run_update():
            try:
                await KlineService.batch_update_kline_async(force_update=data.force_update, max_concurrent=3)
            finally:
                dashboard = getattr(app.state, 'dashboard', None)
                if dashboard is not None:
                    dashboard.invalidate()

        create_task(run_update(), name="manual-kline-update")
        return success_response(message='K线更新任务已启动')
    except DatabaseUnavailableError:
        raise
    except Exception as exc:
        logger.error(f'POST /api/monitor/update-kline failed: {exc}')
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)
