"""Real wall-clock behaviour: deadlines on genuinely slow tools, and real failures.

These use the real clock with sub-second timings, so the whole file runs in
well under a second.
"""

from __future__ import annotations

import time

import pytest

from toolchaos import FaultInjector, FaultProfile, FaultSpec, FaultType, RealClock, Tool
from toolchaos.errors import ToolTimeoutError


def slow(seconds: float) -> dict[str, str]:
    time.sleep(seconds)
    return {"ok": "yes"}


def test_slow_real_tool_is_cut_off_at_its_deadline() -> None:
    inj = FaultInjector(FaultProfile.none(), clock=RealClock())
    tool = inj.wrap(Tool("slow", lambda: slow(2.0), deadline_s=0.1))
    started = time.monotonic()
    with pytest.raises(ToolTimeoutError) as exc:
        tool()
    assert time.monotonic() - started < 1.0
    assert exc.value.injected is False, "the tool really was slow; we didn't inject this"
    assert inj.log.events == []
    assert inj.log.calls[0].error == "ToolTimeoutError"


def test_deadlines_can_be_disabled() -> None:
    inj = FaultInjector(FaultProfile.none(), clock=RealClock(), enforce_deadlines=False)
    tool = inj.wrap(Tool("slow", lambda: slow(0.15), deadline_s=0.01))
    assert tool() == '{"ok": "yes"}'


def test_real_exceptions_pass_through_and_are_not_logged_as_faults() -> None:
    def broken(order_id: str) -> None:
        raise ValueError(f"no such order {order_id}")

    inj = FaultInjector(FaultProfile.none(), clock=RealClock())
    with pytest.raises(ValueError, match="no such order A9"):
        inj.wrap(broken)(order_id="A9")
    assert inj.log.events == []
    assert inj.log.calls[0].error == "ValueError"


def test_injected_latency_really_sleeps_on_the_real_clock() -> None:
    profile = FaultProfile.single(FaultType.LATENCY, delay_s=(0.05, 0.05))
    inj = FaultInjector(profile, clock=RealClock())
    tool = inj.wrap(Tool("fast", lambda: {"ok": 1}, deadline_s=1.0))
    started = time.monotonic()
    tool()
    assert time.monotonic() - started >= 0.05


def test_injected_latency_counts_against_the_real_call_deadline() -> None:
    profile = FaultProfile("p", (FaultSpec(FaultType.LATENCY, rate=1.0, delay_s=(0.15, 0.15)),))
    inj = FaultInjector(profile, clock=RealClock())
    # 0.15 s injected + 0.15 s real work > 0.25 s deadline
    tool = inj.wrap(Tool("t", lambda: slow(0.15), deadline_s=0.25))
    with pytest.raises(ToolTimeoutError) as exc:
        tool()
    assert exc.value.injected is False


def test_wrap_plain_function_uses_name_and_docstring() -> None:
    def get_refund_status(order_id: str) -> dict[str, str]:
        """Return the refund status for an order."""
        return {"order_id": order_id, "refund": "pending"}

    inj = FaultInjector(FaultProfile.none())
    wrapped = inj.wrap(get_refund_status, deadline_s=3.0)
    assert wrapped.name == "get_refund_status"
    assert wrapped.tool.description == "Return the refund status for an order."
    assert wrapped.tool.deadline_s == 3.0
    assert "refund" in wrapped(order_id="A1")
