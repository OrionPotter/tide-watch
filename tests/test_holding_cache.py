import asyncio
from unittest.mock import AsyncMock
import pytest
from services.portfolio_service import PortfolioService as Service


@pytest.mark.asyncio
async def test_quotes(monkeypatch):
    monkeypatch.setattr(Service, "_holding_cache", {})
    quote = AsyncMock(return_value=("600000", 10, None, None))
    monkeypatch.setattr(Service, "_fetch_stock_price", quote)
    monkeypatch.setattr("services.dividends.dividend_ttm", lambda code: 0.5)
    limit = asyncio.Semaphore(2)

    async def read(refresh=False):
        return await Service._holding_quote("600000", limit, refresh)

    await asyncio.gather(read(), read())
    assert await read() == ("600000", 10, 0.5, 5)
    assert quote.await_count == 1
    await read(True)
    assert quote.await_count == 2
    Service._holding_cache.clear()
    quote.return_value = ("600000", None, None, None)
    await read()
    await read()
    assert quote.await_count == 4
