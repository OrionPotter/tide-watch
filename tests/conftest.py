import pytest
import asyncio
import shutil
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from unittest.mock import AsyncMock, patch
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
pytest_plugins = ('pytest_asyncio',)


@pytest.fixture
def work_dir():
    path = Path(tempfile.mkdtemp(prefix='tidewatch-test-'))
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture(scope='session')
def event_loop():
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


@pytest.fixture
def mock_db_conn():
    mock_conn = AsyncMock()
    mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
    mock_conn.__aexit__ = AsyncMock(return_value=None)
    return mock_conn


@pytest.fixture
def client(mock_db_conn):
    with patch('utils.db.init_db_pool', new_callable=AsyncMock), \
         patch('utils.db.close_db_pool', new_callable=AsyncMock), \
         patch('utils.db.get_db_conn', return_value=mock_db_conn):
        app = FastAPI()
        from api.router_registry import register_api_routers
        from fastapi.encoders import jsonable_encoder
        from fastapi.exceptions import RequestValidationError
        from utils.api_helpers import DATABASE_UNAVAILABLE_MESSAGE, sanitize_non_finite
        from utils.db import DatabaseUnavailableError

        @app.exception_handler(RequestValidationError)
        async def handle_request_validation(request: Request, exc: RequestValidationError):
            detail = sanitize_non_finite(jsonable_encoder(exc.errors()))
            return JSONResponse(status_code=422, content={'detail': detail})

        @app.exception_handler(DatabaseUnavailableError)
        async def handle_database_unavailable(request: Request, exc: DatabaseUnavailableError):
            return JSONResponse(status_code=503, content={'detail': DATABASE_UNAVAILABLE_MESSAGE})

        register_api_routers(app)
        with TestClient(app) as test_client:
            yield test_client


@pytest.fixture(autouse=True)
def reset_monitor_cache():
    from api import monitor_routes
    from services import dividends, eps_service, market_data, screener_service, t_trade_service
    from services.portfolio_service import PortfolioService

    def clear_new_caches():
        monitor_routes._monitor_cache['data'] = None
        monitor_routes._monitor_cache['timestamp'] = None
        PortfolioService.reset_caches()
        eps_service.clear_eps_cache()
        dividends.clear_caches()
        market_data.reset_caches()
        screener_service.reset_caches()
        t_trade_service.reset_caches()

    clear_new_caches()
    yield
    clear_new_caches()
