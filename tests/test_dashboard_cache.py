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
async def test_snapshot_failure_falls_back_to_stale(monkeypatch):
    cache = routes.DashboardCache()
    cache.snapshot = {'timestamp': 'old'}
    cache.created = routes.time.monotonic() - 301
    monkeypatch.setattr(routes, 'build_dashboard', AsyncMock(side_effect=RuntimeError))
    assert await cache.read() == {'timestamp': 'old', 'stale': True}


@pytest.mark.asyncio
async def test_snapshot_failure_without_snapshot_returns_503(monkeypatch):
    cache = routes.DashboardCache()
    monkeypatch.setattr(routes, 'build_dashboard', AsyncMock(side_effect=RuntimeError))
    with pytest.raises(routes.HTTPException) as exc:
        await cache.read()
    assert exc.value.status_code == 503


@pytest.mark.asyncio
async def test_expired_snapshot_returns_stale_immediately(monkeypatch):
    cache = routes.DashboardCache()
    cache.snapshot = {'v': 0}
    cache.created = routes.time.monotonic() - 301
    release = asyncio.Event()

    async def build(refresh=False):
        await release.wait()
        return {'v': 1}

    monkeypatch.setattr(routes, 'build_dashboard', build)
    assert await asyncio.wait_for(cache.read(), timeout=0.1) == {'v': 0, 'stale': True}
    release.set()
    await cache.task


@pytest.mark.asyncio
async def test_invalidate_during_build_rebuilds(monkeypatch):
    cache = routes.DashboardCache()
    started = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def build(refresh=False):
        calls.append(refresh)
        if len(calls) == 1:
            started.set()
            await release.wait()
            return {'v': 0}
        return {'v': 1}

    monkeypatch.setattr(routes, 'build_dashboard', build)
    first = asyncio.create_task(cache.read())
    await started.wait()
    second = asyncio.create_task(cache.read(refresh=True))
    await asyncio.sleep(0)
    release.set()
    assert await first == {'v': 1}
    assert await second == {'v': 1}
    assert cache.snapshot == {'v': 1}
    assert calls == [False, True]


@pytest.mark.asyncio
async def test_invalidate_clears_snapshot_and_forces_refresh(monkeypatch):
    cache = routes.DashboardCache()
    build = AsyncMock(side_effect=[{'v': 0}, {'v': 1}])
    monkeypatch.setattr(routes, 'build_dashboard', build)
    assert await cache.read() == {'v': 0}
    cache.invalidate()
    assert cache.snapshot is None
    assert await cache.read() == {'v': 1}
    assert build.await_args_list[-1].kwargs == {'refresh': True}
