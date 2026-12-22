import asyncio
import time

from fastapi import APIRouter, HTTPException, Request

from services.dashboard_service import DashboardService
from services.monitor_service import MonitorService
from services.portfolio_service import PortfolioService
from utils.api_helpers import INTERNAL_ERROR_MESSAGE, current_timestamp, success_response
from utils.db import DatabaseUnavailableError
from utils.logger import get_logger

logger = get_logger('dashboard_routes')
dashboard_router = APIRouter()


async def build_dashboard(refresh=False):
    monitor_stocks, portfolio_data = await asyncio.gather(
        MonitorService.get_enriched_monitor_data(refresh=refresh),
        PortfolioService.get_portfolio_data(refresh=refresh),
    )
    portfolio_rows, portfolio_summary = portfolio_data
    data = DashboardService.build_payload(monitor_stocks, portfolio_rows, portfolio_summary)
    return success_response(timestamp=current_timestamp(), data=data, clean_nan=True)


class DashboardCache:
    """Single portfolio, scoped to one FastAPI application lifespan."""

    def __init__(self):
        self.snapshot = None
        self.created = 0
        self.generation = 0
        self.task = None
        self._next_force = False

    def invalidate(self):
        self.generation += 1
        self.snapshot = None
        self.created = 0
        self._next_force = True

    async def _update(self, force=False):
        try:
            force_next = force
            while True:
                self._next_force = False
                version = self.generation
                result = await build_dashboard(refresh=force_next)
                if self.generation == version:
                    self.snapshot = result
                    self.created = time.monotonic()
                    return result
                force_next = self._next_force or force_next
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception('首页快照更新失败')
            return None

    def start(self, force=False):
        if self.task is None or self.task.done():
            run_force = force or self._next_force
            self.task = asyncio.create_task(self._update(run_force))
        elif force and not self._next_force:
            self._next_force = True
            self.generation += 1
        return self.task

    async def read(self, refresh=False, wait=False):
        age = time.monotonic() - self.created
        if self.snapshot is not None and not refresh:
            if age < 30:
                return self.snapshot
            if age < 300 and not wait:
                self.start()
                return dict(self.snapshot, stale=True)
        result = await asyncio.shield(self.start(force=refresh))
        if result is None:
            if self.snapshot is not None:
                return dict(self.snapshot, stale=True)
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
    except DatabaseUnavailableError:
        raise
    except Exception as exc:
        logger.error(f'GET /api/dashboard failed: {exc}')
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)
