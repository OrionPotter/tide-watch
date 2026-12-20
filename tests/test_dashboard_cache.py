import asyncio
from unittest.mock import AsyncMock

import pytest

from api import dashboard_routes as routes


@pytest.mark.asyncio
async def test_snapshot(monkeypatch):
    cache = routes.DashboardCache()
    build = AsyncMock(side_effect=[{'v': i} for i in range(4)])
    monkeypatch.setattr(routes, 'build_dashboard', build)
    assert await asyncio.gather(cache.read(), cache.read()) == [{'v': 0}] * 2
    assert await cache.read() == {'v': 0}
    assert build.await_count == 1
    cache.created -= 31
    assert await cache.read() == {'v': 0, 'stale': True}
    assert await cache.read(wait=True) == {'v': 1}
    assert await cache.read(refresh=True) == {'v': 2}
    cache.invalidate()
    assert await cache.read() == {'v': 3}


@pytest.mark.asyncio
async def test_snapshot_failure(monkeypatch):
    cache = routes.DashboardCache()
    cache.snapshot = {'timestamp': 'old'}
    cache.created = routes.time.monotonic() - 301
    monkeypatch.setattr(routes, 'build_dashboard', AsyncMock(side_effect=RuntimeError))
    with pytest.raises(routes.HTTPException) as exc:
        await cache.read()
    assert exc.value.status_code == 503
