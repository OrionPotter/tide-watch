import asyncio
from collections.abc import Coroutine
from typing import Any

from utils.logger import get_logger

logger = get_logger("background_tasks")
_tasks: set[asyncio.Task[Any]] = set()


def create_task(coro: Coroutine[Any, Any, Any], *, name: str) -> asyncio.Task[Any]:
    try:
        task = asyncio.create_task(coro, name=name)
    except Exception:
        coro.close()
        raise
    if task is None:
        # Allows lightweight test doubles to replace asyncio.create_task.
        coro.close()
        return task
    _tasks.add(task)

    def _done(completed: asyncio.Task[Any]) -> None:
        _tasks.discard(completed)
        if completed.cancelled():
            return
        try:
            completed.result()
        except Exception:
            logger.exception("后台任务失败: %s", name)

    task.add_done_callback(_done)
    return task


async def shutdown() -> None:
    tasks = list(_tasks)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _tasks.clear()
