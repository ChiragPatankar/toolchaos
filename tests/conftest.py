from __future__ import annotations

from typing import Any

import pytest

from toolchaos import FakeClock, FaultInjector, FaultProfile, FaultSpec, Tool

ORDER = {
    "order_id": "A1001",
    "status": "shipped",
    "total": 59.99,
    "item_count": 3,
    "ordered_on": "2026-11-02",
    "express": False,
}


class CountingTool:
    """A fake ``lookup_order`` that counts how often the real function ran."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, order_id: str) -> dict[str, Any]:
        self.calls += 1
        return {**ORDER, "order_id": order_id}


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def lookup() -> CountingTool:
    return CountingTool()


def make_tool(fn: Any, name: str = "lookup_order", deadline_s: float = 10.0) -> Tool:
    return Tool(name=name, fn=fn, deadline_s=deadline_s)


def injector_for(
    spec_or_profile: FaultSpec | FaultProfile,
    clock: FakeClock,
    seed: int = 0,
) -> FaultInjector:
    profile = (
        spec_or_profile
        if isinstance(spec_or_profile, FaultProfile)
        else FaultProfile(name="test", faults=(spec_or_profile,))
    )
    return FaultInjector(profile, seed=seed, clock=clock, enforce_deadlines=False)
