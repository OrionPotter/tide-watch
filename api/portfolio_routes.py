from fastapi import APIRouter, HTTPException

from api.route_helpers import bool_status_response
from repositories.portfolio_repository import StockRepository
from schemas.portfolio import PortfolioStockCreate, PortfolioStockUpdate
from services.portfolio_service import PortfolioService
from utils.api_helpers import INTERNAL_ERROR_MESSAGE, current_timestamp, success_response
from utils.db import DatabaseUnavailableError
from utils.logger import get_logger

logger = get_logger('portfolio_routes')

portfolio_router = APIRouter()


@portfolio_router.get('')
async def get_portfolio():
    logger.info('GET /api/portfolio')
    try:
        rows, summary = await PortfolioService.get_portfolio_data()
        return success_response(
            timestamp=current_timestamp(),
            rows=rows,
            summary=summary,
            clean_nan=True,
        )
    except DatabaseUnavailableError:
        raise
    except Exception as exc:
        logger.error(f'GET /api/portfolio failed: {exc}')
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@portfolio_router.post('')
async def create_stock(data: PortfolioStockCreate):
    logger.info(f'POST /api/portfolio {data.code}')
    try:
        success, msg = await StockRepository.add(data.code, data.name, data.cost_price, data.shares)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return bool_status_response(success, msg, msg)


@portfolio_router.put('/{code}')
async def update_stock(code: str, data: PortfolioStockUpdate):
    logger.info(f'PUT /api/portfolio/{code}')
    updates = data.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail='请提供要更新的字段')
    if any(value is None for value in updates.values()):
        raise HTTPException(status_code=400, detail='更新的字段不能为空')
    try:
        success = await StockRepository.update(code, **updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return bool_status_response(success, '更新成功', '更新失败')


@portfolio_router.delete('/{code}')
async def delete_stock(code: str):
    logger.info(f'DELETE /api/portfolio/{code}')
    success = await StockRepository.delete(code)
    return bool_status_response(success, '删除成功', '删除失败')
