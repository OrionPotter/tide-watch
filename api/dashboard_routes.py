import asyncio
import time

from fastapi import APIRouter, HTTPException, Request

from services.dashboard_service import DashboardService
from services.monitor_service import MonitorService
from utils.api_helpers import INTERNAL_ERROR_MESSAGE, current_timestamp, success_response
from utils.logger import get_logger

logger = get_logger('dashboard_routes')
dashboard_router = APIRouter()


async def build_dashboard(refresh=False):
    monitor_stocks = await MonitorService.get_enriched_monitor_data()
    if refresh:
        data = await DashboardService.get_dashboard_data(monitor_stocks, refresh=True)
    else:
        data = await DashboardService.get_dashboard_data(monitor_stocks)
    return success_response(timestamp=current_timestamp(), data=data, clean_nan=True)


class DashboardCache:
    """Single portfolio, scoped to one FastAPI application lifespan."""

    def __init__(self):
        self.snapshot = None
        self.created = 0
        self.generation = 0
        self.task = None

    def invalidate(self):
        self.generation += 1
        self.snapshot = None

    async def _update(self):
        try:
            while True:
                version = self.generation
                result = await build_dashboard(refresh=True)
                if self.generation == version:
                    self.snapshot = result
                    self.created = time.monotonic()
                    return result
        except Exception:
            logger.exception('首页快照更新失败')
            return None

    def start(self):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._update())
        return self.task

    async def read(self, refresh=False, wait=False):
        age = time.monotonic() - self.created
        if self.snapshot is not None and not refresh:
            if age < 30:
                return self.snapshot
            if age < 300 and not wait:
                self.start()
                return dict(self.snapshot, stale=True)
        result = await asyncio.shield(self.start())
        if result is None:
            raise HTTPException(503, '首页数据暂时不可用')
        return result

    async def close(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


@dashboard_router.get('')
async def get_dashboard(request: Request, refresh: bool = False, wait: bool = False):
    try:
        cache = getattr(request.app.state, 'dashboard', None)
        if cache is None:
            return await build_dashboard(refresh)
        return await cache.read(refresh, wait)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f'GET /api/dashboard failed: {exc}')
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)
