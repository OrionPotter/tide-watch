from unittest.mock import AsyncMock
import pytest
from services.portfolio_service import PortfolioService as Service


@pytest.mark.asyncio
async def test_holding_quotes_cache_and_refresh(monkeypatch):
    monkeypatch.setattr(Service, "_holding_cache", {})
    prices = AsyncMock(return_value={"600000": 10})
    monkeypatch.setattr(Service, "get_batch_prices", prices)
    monkeypatch.setattr("services.dividends.dividend_ttm", lambda code: 0.5)

    assert await Service._holding_quotes(["600000"]) == [("600000", 10, 0.5, 5)]
    assert await Service._holding_quotes(["600000"]) == [("600000", 10, 0.5, 5)]
    prices.assert_awaited_once_with(["600000"], force_refresh=False)

    assert await Service._holding_quotes(["600000"], refresh=True) == [("600000", 10, 0.5, 5)]
    assert prices.await_count == 2
    assert prices.await_args == ((["600000"],), {"force_refresh": True})

    Service._holding_cache.clear()
    prices.return_value = {"600000": None}
    assert await Service._holding_quotes(["600000"]) == [("600000", None, None, None)]
    assert await Service._holding_quotes(["600000"]) == [("600000", None, None, None)]
    assert prices.await_count == 4
