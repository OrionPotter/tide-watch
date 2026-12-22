from fastapi import APIRouter, HTTPException, Query

from services.t_trade_service import TTradeService
from utils.api_helpers import INTERNAL_ERROR_MESSAGE, current_timestamp, success_response
from utils.db import DatabaseUnavailableError
from utils.logger import get_logger

logger = get_logger('t_trade_routes')
t_trade_router = APIRouter()


@t_trade_router.get('/overview')
async def get_t_trade_overview(refresh: bool = Query(False)):
    logger.info('GET /api/t-trade/overview')
    try:
        data = await TTradeService.get_overview(refresh=refresh)
        return success_response(timestamp=current_timestamp(), data=data, clean_nan=True)
    except DatabaseUnavailableError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception('GET /api/t-trade/overview failed: %s', exc)
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@t_trade_router.get('/detail')
async def get_t_trade_detail(
    code: str = Query(..., min_length=1),
    timeframe: str = Query('5m'),
    refresh: bool = Query(False),
):
    logger.info('GET /api/t-trade/detail %s %s', code, timeframe)
    try:
        data = await TTradeService.get_detail(code, timeframe=timeframe, refresh=refresh)
        return success_response(timestamp=current_timestamp(), data=data, clean_nan=True)
    except DatabaseUnavailableError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        logger.exception('GET /api/t-trade/detail failed: %s', exc)
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)
