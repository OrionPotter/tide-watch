from fastapi import APIRouter, HTTPException, Query

from services.screener_service import ScreenerService
from utils.api_helpers import INTERNAL_ERROR_MESSAGE, current_timestamp, success_response
from utils.db import DatabaseUnavailableError
from utils.logger import get_logger

logger = get_logger('screener_routes')
screener_router = APIRouter()


@screener_router.get('')
async def screen_stocks(
    strategy: str = Query('macd'),
    mode: str | None = Query(None),
    pool: str = Query('watchlist'),
    refresh: bool = Query(False),
):
    logger.info('GET /api/screener %s %s %s', strategy, mode, pool)
    try:
        data = await ScreenerService.screen(
            strategy=strategy,
            mode=mode,
            pool=pool,
            refresh=refresh,
        )
        return success_response(timestamp=current_timestamp(), data=data, clean_nan=True)
    except DatabaseUnavailableError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        logger.exception('GET /api/screener failed: %s', exc)
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)
