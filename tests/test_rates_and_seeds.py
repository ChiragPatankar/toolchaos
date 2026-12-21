"""Fault rates, seeds and targeting: the guarantees that make runs repeatable."""

from __future__ import annotations

import concurrent.futures
import contextlib

import pytest
from conftest import CountingTool, injector_for, make_tool

from toolchaos import FakeClock, FaultProfile, FaultSpec, FaultType, ToolError


def fault_pattern(seed: int, n: int = 40, rate: float = 0.5) -> list[bool]:
    inj = injector_for(FaultSpec(FaultType.ERROR, rate=rate), FakeClock(), seed=seed)
    tool = inj.wrap(make_tool(CountingTool()))
    pattern = []
    for _ in range(n):
        try:
            tool(order_id="A1")
            pattern.append(False)
        except ToolError:
            pattern.append(True)
    return pattern


def test_rate_zero_never_faults_and_rate_one_always_does(clock: FakeClock) -> None:
    assert not any(fault_pattern(seed=1, n=200, rate=0.0))
    assert all(fault_pattern(seed=1, n=200, rate=1.0))


def test_observed_rate_matches_configured_rate() -> None:
    # Deterministic for a fixed seed, so this can't flake: same 2000 draws every run.
    hits = sum(fault_pattern(seed=123, n=2000, rate=0.3))
    assert 0.27 <= hits / 2000 <= 0.33


def test_same_seed_same_faults_different_seed_different_faults() -> None:
    assert fault_pattern(seed=7) == fault_pattern(seed=7)
    assert fault_pattern(seed=7) != fault_pattern(seed=8)


def test_faults_on_one_tool_do_not_depend_on_calls_to_another() -> None:
    """An agent that calls an extra tool must not shift the faults on the others."""
    profile = FaultProfile("p", (FaultSpec(FaultType.ERROR, rate=0.5),))

    def run(interleave: bool) -> list[int]:
        inj = injector_for(profile, FakeClock(), seed=99)
        order = inj.wrap(make_tool(CountingTool(), name="lookup_order"))
        search = inj.wrap(make_tool(lambda q: [], name="search_help_articles"))
        for i in range(30):
            if interleave and i % 3 == 0:
                with contextlib.suppress(ToolError):
                    search(q="refund")
            with contextlib.suppress(ToolError):
                order(order_id="A1")
        return [e.call_index for e in inj.log.events if e.tool == "lookup_order"]

    assert run(interleave=False) == run(interleave=True)


def test_tools_filter_targets_only_named_tools(clock: FakeClock) -> None:
    spec = FaultSpec(FaultType.ERROR, rate=1.0, tools=frozenset({"lookup_order"}))
    inj = injector_for(spec, clock)
    search = inj.wrap(make_tool(lambda q: ["article"], name="search_help_articles"))
    order = inj.wrap(make_tool(CountingTool(), name="lookup_order"))
    assert search(q="x") == '["article"]'
    with pytest.raises(ToolError):
        order(order_id="A1")
    assert [e.tool for e in inj.log.events] == ["lookup_order"]


def test_max_injections_models_a_transient_failure(clock: FakeClock) -> None:
    spec = FaultSpec(FaultType.ERROR, rate=1.0, mode="http_500", max_injections=2)
    inj = injector_for(spec, clock)
    tool = inj.wrap(make_tool(CountingTool()))
    outcomes = []
    for _ in range(5):
        try:
            tool(order_id="A1")
            outcomes.append("ok")
        except ToolError:
            outcomes.append("fail")
    assert outcomes == ["fail", "fail", "ok", "ok", "ok"]


def test_at_most_one_fault_per_call_first_spec_wins(clock: FakeClock) -> None:
    profile = FaultProfile(
        "two",
        (
            FaultSpec(FaultType.LATENCY, rate=1.0, delay_s=(1, 1)),
            FaultSpec(FaultType.ERROR, rate=1.0),
        ),
    )
    inj = injector_for(profile, clock)
    tool = inj.wrap(make_tool(CountingTool()))
    for _ in range(10):
        tool(order_id="A1")  # never raises: the latency spec always wins
    assert len(inj.log.events) == 10
    assert {e.fault_type for e in inj.log.events} == {FaultType.LATENCY}


def test_mixed_profile_draws_later_specs_when_earlier_miss(clock: FakeClock) -> None:
    profile = FaultProfile(
        "mixed",
        (
            FaultSpec(FaultType.ERROR, rate=0.3, mode="http_500"),
            FaultSpec(FaultType.WRONG_DATA, rate=0.3, mode="empty"),
        ),
    )
    inj = injector_for(profile, clock, seed=5)
    tool = inj.wrap(make_tool(CountingTool()))
    for _ in range(200):
        with contextlib.suppress(ToolError):
            tool(order_id="A1")
    counts = inj.log.counts()
    assert counts.keys() == {"error", "wrong_data"}
    assert len(inj.log.events) == sum(1 for c in inj.log.calls if c.fault_type is not None)


def test_concurrent_calls_get_unique_call_indexes(clock: FakeClock) -> None:
    inj = injector_for(FaultSpec(FaultType.LATENCY, rate=0.5, delay_s=(0, 0)), clock)
    tool = inj.wrap(make_tool(CountingTool()))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: tool(order_id="A1"), range(200)))
    assert sorted(c.call_index for c in inj.log.calls) == list(range(200))
