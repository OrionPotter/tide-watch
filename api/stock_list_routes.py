from datetime import datetime
from fastapi import APIRouter, HTTPException, Query
from services.stock_list_service import StockListService
from utils.api_helpers import INTERNAL_ERROR_MESSAGE
from utils.db import DatabaseUnavailableError
from utils.logger import get_logger

logger = get_logger('stock_list_routes')

stock_list_router = APIRouter()


@stock_list_router.get('')
async def get_stock_list(
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """分页获取股票代码"""
    logger.info("GET /api/stock-list - 请求开始")
    try:
        stocks = await StockListService.get_all_stocks_async(limit=limit, offset=offset)
        result = {
            'status': 'success',
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'count': len(stocks),
            'limit': limit,
            'offset': offset,
            'data': [stock.to_dict() for stock in stocks]
        }
        logger.info(f"GET /api/stock-list - 返回成功，股票数量: {len(stocks)}")
        return result
    except DatabaseUnavailableError:
        raise
    except Exception as e:
        logger.error(f"GET /api/stock-list - 请求失败: {e}")
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@stock_list_router.get('/count')
async def get_stock_count():
    """获取股票总数"""
    logger.info("GET /api/stock-list/count - 请求开始")
    try:
        count = await StockListService.get_stock_count_async()
        result = {
            'status': 'success',
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'count': count
        }
        logger.info(f"GET /api/stock-list/count - 返回成功，股票总数: {count}")
        return result
    except DatabaseUnavailableError:
        raise
    except Exception as e:
        logger.error(f"GET /api/stock-list/count - 请求失败: {e}")
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@stock_list_router.get('/{code}')
async def get_stock_by_code(code: str):
    """根据代码获取股票"""
    logger.info(f"GET /api/stock-list/{code} - 请求开始")
    try:
        stock = await StockListService.get_stock_by_code_async(code)
        if stock:
            result = {
                'status': 'success',
                'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'data': stock.to_dict()
            }
            logger.info(f"GET /api/stock-list/{code} - 返回成功")
            return result
        logger.warning(f"GET /api/stock-list/{code} - 股票不存在")
        raise HTTPException(status_code=404, detail="股票不存在")
    except HTTPException:
        raise
    except DatabaseUnavailableError:
        raise
    except Exception as e:
        logger.error(f"GET /api/stock-list/{code} - 请求失败: {e}")
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@stock_list_router.get('/search/{keyword}')
async def search_stocks(keyword: str, limit: int = Query(50, ge=1, le=200)):
    """搜索股票"""
    logger.info(f"GET /api/stock-list/search/{keyword} - 请求开始")
    try:
        stocks = await StockListService.search_stocks_async(keyword, limit=limit)
        result = {
            'status': 'success',
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'count': len(stocks),
            'data': [stock.to_dict() for stock in stocks]
        }
        logger.info(f"GET /api/stock-list/search/{keyword} - 返回成功，匹配数量: {len(stocks)}")
        return result
    except DatabaseUnavailableError:
        raise
    except Exception as e:
        logger.error(f"GET /api/stock-list/search/{keyword} - 请求失败: {e}")
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@stock_list_router.post('/update')
async def update_stock_list():
    """手动更新股票列表"""
    logger.info("POST /api/stock-list/update - 请求开始")
    try:
        success, message = await StockListService.update_stock_list_async()
        result = {
            'status': 'success' if success else 'error',
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'message': message
        }
        logger.info(f"POST /api/stock-list/update - 返回成功: {message}")
        return result
    except DatabaseUnavailableError:
        raise
    except Exception as e:
        logger.error(f"POST /api/stock-list/update - 请求失败: {e}")
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)
