import asyncio
import os
import time
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from api.router_registry import register_api_routers
from utils.api_helpers import (
    DATABASE_UNAVAILABLE_MESSAGE,
    INTERNAL_ERROR_MESSAGE,
    sanitize_non_finite,
)
from utils.db import DatabaseUnavailableError, close_db_pool, init_db_pool
from utils.logger import get_logger
from utils.paths import STATIC_DIR
from utils.security import SecurityMiddleware, get_cors_origins
from utils.template_renderer import render_page

load_dotenv()
logger = get_logger('app')


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await init_db_pool()
        logger.info('数据库连接池已初始化')
    except DatabaseUnavailableError:
        logger.warning('数据库不可用，服务将以降级模式启动')

    start_background_tasks()

    from services.scheduler_service import SchedulerService
    from services.background_task_service import shutdown as shutdown_background_tasks

    SchedulerService.start()

    if os.getenv('AUTO_UPDATE_KLINE', 'true').lower() == 'true':
        from services.kline_service import KlineService

        SchedulerService.add_cron_job(
            KlineService.auto_update_kline_data_async,
            hour=15,
            minute=5,
            job_id='daily_kline_update',
        )

    if os.getenv('AUTO_UPDATE_STOCK_LIST', 'true').lower() == 'true':
        from services.stock_list_service import StockListService

        SchedulerService.add_cron_job(
            StockListService.auto_update_stock_list_async,
            hour=12,
            minute=0,
            job_id='daily_stock_list_update',
        )

    from api.dashboard_routes import DashboardCache

    app.state.dashboard = DashboardCache()
    try:
        yield
    finally:
        await app.state.dashboard.close()
        SchedulerService.shutdown()
        await shutdown_background_tasks()
        await close_db_pool()
        logger.info('数据库连接池已关闭')


PAGE_TEMPLATES = {
    '/': 'index.html',
    '/admin': 'admin.html',
    '/analysis': 'analysis.html',
    '/learn': 'learn.html',
    '/monitor': 'monitor.html',
    '/recaps': 'recaps.html',
    '/screener': 'screener.html',
    '/t-trade': 't_trade.html',
    '/tools': 'tools.html',
}


def register_page_routes(app: FastAPI) -> None:
    for path, template_name in PAGE_TEMPLATES.items():
        async def page(request: Request, template_name: str = template_name):
            return render_page(template_name, request)

        app.get(path, response_class=HTMLResponse)(page)


def create_app() -> FastAPI:
    app = FastAPI(lifespan=lifespan)
    app.mount('/static', StaticFiles(directory=str(STATIC_DIR)), name='static')
    cors_origins = get_cors_origins()
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=os.getenv('CORS_ALLOW_CREDENTIALS', 'false').lower() == 'true',
            allow_methods=['*'],
            allow_headers=['*'],
        )
    app.add_middleware(SecurityMiddleware)

    @app.middleware('http')
    async def log_requests(request: Request, call_next):
        path = request.url.path
        if not path.startswith('/static'):
            logger.info('请求开始 %s %s', request.method, path)

        start_time = time.time()
        response = await call_next(request)
        if (request.method in {'POST', 'PUT', 'PATCH', 'DELETE'}
                and response.status_code < 400
                and path.startswith(('/api/portfolio', '/api/admin', '/api/monitor'))
                and hasattr(app.state, 'dashboard')):
            app.state.dashboard.invalidate()
        process_time = time.time() - start_time

        if not path.startswith('/static'):
            logger.info(
                '请求完成: %s %s - 状态 %s - 耗时 %.2fs',
                request.method, path, response.status_code, process_time,
            )
        return response

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(request: Request, exc: RequestValidationError):
        detail = sanitize_non_finite(jsonable_encoder(exc.errors()))
        return JSONResponse(status_code=422, content={'detail': detail})

    @app.exception_handler(DatabaseUnavailableError)
    async def handle_database_unavailable(request: Request, exc: DatabaseUnavailableError):
        logger.error('数据库不可用: %s %s - %s', request.method, request.url.path, exc)
        return JSONResponse(status_code=503, content={'detail': DATABASE_UNAVAILABLE_MESSAGE})

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception):
        logger.exception('请求处理失败: %s %s', request.method, request.url.path)
        return JSONResponse(status_code=500, content={'detail': INTERNAL_ERROR_MESSAGE})

    @app.get('/learn/{slug}', response_class=HTMLResponse)
    async def learn_article_page(request: Request, slug: str):
        return render_page('learn_article.html', request, slug=slug)

    @app.get('/analysis/new', response_class=HTMLResponse)
    async def analysis_create_page(request: Request):
        return render_page('analysis_form.html', request)

    @app.get('/analysis/{report_id}', response_class=HTMLResponse)
    async def analysis_detail_page(request: Request, report_id: int):
        return render_page('analysis_detail.html', request, report_id=report_id)

    @app.get('/recaps/new', response_class=HTMLResponse)
    async def recap_create_page(request: Request):
        return render_page('recap_form.html', request)

    @app.get('/recaps/{record_id}', response_class=HTMLResponse)
    async def recap_detail_page(request: Request, record_id: int):
        return render_page('recap_detail.html', request, record_id=record_id)

    @app.get('/recaps/{record_id}/edit', response_class=HTMLResponse)
    async def recap_edit_page(request: Request, record_id: int):
        return render_page('recap_form.html', request, record_id=record_id)

    register_api_routers(app)
    register_page_routes(app)
    return app


def start_background_tasks():
    if os.getenv('AUTO_UPDATE_KLINE', 'true').lower() != 'true':
        logger.warning('已禁用自动 K 线更新')
        return

    from services.kline_service import KlineService

    async def auto_update():
        try:
            await KlineService.batch_update_kline_async(force_update=False)
        except Exception as exc:
            logger.error(f'启动时自动更新 K 线失败: {exc}')

    asyncio.create_task(auto_update())
    logger.info('K 线后台更新任务已启动')


app = create_app()


if __name__ == '__main__':
    from utils.dev_server import run

    run(app)
