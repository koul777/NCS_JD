"""Run several NCS lookups at once without changing what the caller sees."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable


# The NCS MCP server is a local process shared with other tools, so only a few
# lookups are in flight at a time.
MAX_CONCURRENT_NCS_CALLS = 4


async def call_in_order[Item, Result](
    items: Iterable[Item],
    call: Callable[[Item], Awaitable[Result]],
    *,
    limit: int = MAX_CONCURRENT_NCS_CALLS,
) -> list[Result]:
    """Return results in the order of ``items``, whichever finishes first.

    When a call fails, the calls still running are cancelled and the error is
    raised, as it would be if the calls were made one after another.
    """

    if limit < 1:
        raise ValueError("limit must be at least 1")
    slots = asyncio.Semaphore(limit)

    async def run(item: Item) -> Result:
        async with slots:
            return await call(item)

    tasks = [asyncio.ensure_future(run(item)) for item in items]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


__all__ = ["MAX_CONCURRENT_NCS_CALLS", "call_in_order"]
