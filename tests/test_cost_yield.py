from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from services.portfolio_service import PortfolioService, StockRepository


@pytest.mark.asyncio
@pytest.mark.parametrize("cost,dividend,expected", [(10, 1, 6), (10, 0, 4), (10, None, None), (0, 1, None)])
async def test_cost_yield(monkeypatch, cost, dividend, expected):
    holdings = [
        SimpleNamespace(name="A", code="A", cost_price=cost, shares=100),
        SimpleNamespace(name="B", code="B", cost_price=2*cost, shares=200),
    ]
    monkeypatch.setattr(StockRepository, "get_all", AsyncMock(return_value=holdings))
    quotes = [("A", 20, dividend, None if dividend is None else dividend*5), ("B", 25, 1, 4)]
    monkeypatch.setattr(PortfolioService, "_holding_quotes", AsyncMock(return_value=quotes))
    rows, summary = await PortfolioService.get_portfolio_data()
    assert summary["cost_dividend_yield"] == expected
    assert rows[0]["cost_dividend_yield"] == (dividend*10 if cost and dividend is not None else None)
    assert rows[1]["cost_dividend_yield"] == (5 if cost else None)
