from __future__ import annotations

import asyncio

import pytest

from ncs_jd.application.bounded_calls import call_in_order


@pytest.mark.asyncio
async def test_results_follow_input_order_and_stay_within_the_limit() -> None:
    active = peak = 0

    async def call(item: int) -> int:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.001 * (10 - item))  # Later items finish first.
        active -= 1
        return item * 10

    assert await call_in_order(range(9), call, limit=3) == [item * 10 for item in range(9)]
    assert peak == 3


@pytest.mark.asyncio
async def test_first_failure_is_raised_and_the_rest_are_cancelled() -> None:
    finished: list[int] = []

    async def call(item: int) -> int:
        if item == 1:
            raise RuntimeError("NCS 응답 없음")
        await asyncio.sleep(0.05)
        finished.append(item)
        return item

    with pytest.raises(RuntimeError, match="NCS 응답 없음"):
        await call_in_order(range(8), call, limit=4)
    await asyncio.sleep(0.06)
    assert finished == []


@pytest.mark.asyncio
async def test_no_items_makes_no_calls() -> None:
    async def call(item: int) -> int:  # pragma: no cover - must not run
        raise AssertionError(item)

    assert await call_in_order((), call) == []
