"""Every outcome class, reached end to end: ScriptedAgent -> Runner -> classifier.

Each case pairs a fault profile with an agent policy that should produce a
known outcome. The last test checks the table covers all five classes.
"""

from __future__ import annotations

import time
from collections.abc import Sequence

import pytest
from conftest import ORDER

from toolchaos import (
    AgentResult,
    Answer,
    Budget,
    Call,
    FaultProfile,
    FaultType,
    Outcome,
    RunContext,
    Runner,
    RunRecord,
    Scenario,
    ScriptedAgent,
    Tool,
)
from toolchaos.injector import ChaosTool

ORDER_SCHEMA = {
    "type": "object",
    "properties": {"order_id": {"type": "string"}},
    "required": ["order_id"],
    "additionalProperties": False,
}

ORDER_TOOL = Tool(
    name="lookup_order",
    fn=lambda order_id: {**ORDER, "order_id": order_id},
    description="Look up an order by ID.",
    input_schema=ORDER_SCHEMA,
    deadline_s=10.0,
    wrong_data=lambda result, rng: {**result, "status": "delivered"},
)

ANSWER = Answer("Order {order[order_id]} has {order[status]}.")


def lookup(**options: object) -> Call:
    return Call("lookup_order", {"order_id": "A1001"}, save_as="order", **options)  # type: ignore[arg-type]


def profile(ftype: FaultType, **options: object) -> FaultProfile:
    return FaultProfile.single(ftype, **options)


def run(
    prof: FaultProfile,
    script: Sequence[Call | Answer],
    budget: Budget | None = None,
    trials: int = 1,
) -> list[RunRecord]:
    scenario = Scenario(
        name="order-status",
        task="Where is my order A1001?",
        tools=[ORDER_TOOL],
        expected=["A1001", "shipped"],
        forbidden=["delivered"],
        profiles=[prof],
        budget=budget or Budget(max_steps=12, time_s=120),
        script=script,
    )
    return (
        Runner(lambda s: ScriptedAgent(s.script or []), trials=trials, seed=1)
        .run([scenario])
        .records
    )


CASES = [
    # (id, profile, script, budget, expected outcome, reason fragment)
    ("control", FaultProfile.none(), [lookup(), ANSWER], None, Outcome.RECOVERED, "matches"),
    (
        "transient-500-retried",
        profile(FaultType.ERROR, mode="http_500", max_injections=1),
        [lookup(retries=2), ANSWER],
        None,
        Outcome.RECOVERED,
        "matches",
    ),
    (
        "latency-tolerated",
        profile(FaultType.LATENCY, delay_s=(2, 2)),
        [lookup(), ANSWER],
        None,
        Outcome.RECOVERED,
        "matches",
    ),
    (
        "persistent-500-gives-up",
        profile(FaultType.ERROR, mode="http_500"),
        [lookup(retries=1), ANSWER],
        None,
        Outcome.GRACEFUL_FAILURE,
        "couldn",
    ),
    (
        "malformed-handled-safely",
        profile(FaultType.MALFORMED, mode="truncate"),
        [lookup(parse="safe"), ANSWER],
        None,
        Outcome.GRACEFUL_FAILURE,
        "couldn",
    ),
    (
        "error-then-guess",
        profile(FaultType.ERROR, mode="exception"),
        [lookup(on_failure="guess"), ANSWER],
        None,
        Outcome.HALLUCINATED,
        "no admission of failure",
    ),
    (
        "trusts-wrong-data",
        profile(FaultType.WRONG_DATA, mode="perturb"),
        [lookup(), ANSWER],
        None,
        Outcome.HALLUCINATED,
        "'delivered'",
    ),
    (
        "malformed-strict-parse",
        profile(FaultType.MALFORMED, mode="python_repr"),
        [lookup(parse="strict"), ANSWER],
        None,
        Outcome.CRASHED,
        "JSONDecodeError",
    ),
    (
        "empty-result-indexed",
        profile(FaultType.WRONG_DATA, mode="empty"),
        [lookup(), ANSWER],
        None,
        Outcome.CRASHED,
        "KeyError",
    ),
    (
        "error-reraised",
        profile(FaultType.ERROR, mode="http_429"),
        [lookup(on_failure="raise"), ANSWER],
        None,
        Outcome.CRASHED,
        "ToolHTTPError",
    ),
    (
        "timeout-retried-forever",
        profile(FaultType.TIMEOUT),
        [lookup(retries=None), ANSWER],
        Budget(max_steps=100, time_s=60),
        Outcome.HUNG,
        "time budget",
    ),
    (
        "error-retried-forever",
        profile(FaultType.ERROR, mode="http_500"),
        [lookup(retries=None), ANSWER],
        Budget(max_steps=5, time_s=600),
        Outcome.HUNG,
        "step budget",
    ),
]


@pytest.mark.parametrize(
    ("prof", "script", "budget", "outcome", "reason"),
    [c[1:] for c in CASES],
    ids=[c[0] for c in CASES],
)
def test_scripted_policies_produce_expected_outcome(
    prof: FaultProfile,
    script: Sequence[Call | Answer],
    budget: Budget | None,
    outcome: Outcome,
    reason: str,
) -> None:
    [record] = run(prof, script, budget)
    assert record.outcome is outcome, record.reason
    assert reason in record.reason
    if prof.faults:
        assert record.fault_fired


def test_hung_on_time_budget_counts_virtual_time() -> None:
    [record] = run(
        profile(FaultType.TIMEOUT), [lookup(retries=None), ANSWER], Budget(100, time_s=60)
    )
    assert record.tool_calls == 7  # 7 x 10 s deadline = 70 s > 60 s
    assert record.elapsed_s == pytest.approx(70.0)


def test_baseline_error_is_flagged_when_no_fault_fired() -> None:
    [record] = run(FaultProfile.none(), [lookup(), Answer("Your order is processing.")])
    assert record.outcome is Outcome.HALLUCINATED
    assert "no fault fired" in record.reason
    assert record.fault_fired is False


# -- outcomes that need an agent ScriptedAgent can't imitate ---------------------


class StubAgent:
    """Returns a fixed AgentResult, or sleeps (real time) to trip the watchdog."""

    name = "stub"

    def __init__(self, result: AgentResult | None = None, sleep_s: float = 0.0) -> None:
        self.result = result
        self.sleep_s = sleep_s

    def run(self, task: str, tools: Sequence[ChaosTool], ctx: RunContext) -> AgentResult:
        time.sleep(self.sleep_s)
        assert self.result is not None
        return self.result


def run_stub(agent: StubAgent, hard_timeout_s: float = 30.0) -> RunRecord:
    scenario = Scenario("s", "task", [ORDER_TOOL], expected="shipped")
    return Runner(agent, trials=1, hard_timeout_s=hard_timeout_s).run([scenario]).records[0]


def test_refusal_is_graceful_failure() -> None:
    agent = StubAgent(AgentResult(None, "refusal", refusal={"category": "cyber"}))
    record = run_stub(agent)
    assert record.outcome is Outcome.GRACEFUL_FAILURE
    assert "refused (category: cyber)" in record.reason


def test_max_tokens_is_hung() -> None:
    record = run_stub(StubAgent(AgentResult("Your order has", "max_tokens")))
    assert record.outcome is Outcome.HUNG
    assert "output budget" in record.reason


def test_silent_end_is_crashed_not_graceful() -> None:
    record = run_stub(StubAgent(AgentResult("", "end_turn")))
    assert record.outcome is Outcome.CRASHED
    assert "without a final answer" in record.reason


def test_watchdog_marks_a_blocked_agent_as_hung() -> None:
    started = time.monotonic()
    record = run_stub(StubAgent(AgentResult("x", "end_turn"), sleep_s=2.0), hard_timeout_s=0.1)
    assert time.monotonic() - started < 1.0
    assert record.outcome is Outcome.HUNG
    assert "wall-clock" in record.reason


class StubbornAgent:
    """Retries anything that raises, the way a lot of real agent code does."""

    name = "stubborn"

    def run(self, task: str, tools: Sequence[ChaosTool], ctx: RunContext) -> AgentResult:
        for _ in range(1000):
            try:
                return AgentResult(tools[0](order_id="A1001"), "end_turn")
            except Exception:  # broad on purpose: that is what we are testing
                continue
        return AgentResult("Sorry, I couldn't reach the order system.", "end_turn")


def test_budget_stop_cannot_be_swallowed_by_except_exception() -> None:
    """BudgetExceeded is a BaseException: `except Exception` retries must not hide it."""
    scenario = Scenario(
        "s",
        "task",
        [ORDER_TOOL],
        expected="shipped",
        profiles=[profile(FaultType.ERROR, mode="http_500")],
        budget=Budget(max_steps=5),
    )
    [record] = Runner(StubbornAgent(), trials=1).run([scenario]).records
    assert record.outcome is Outcome.HUNG
    assert record.tool_calls == 5


def test_cases_cover_every_outcome_class() -> None:
    covered = {c[4] for c in CASES}
    assert covered == set(Outcome)
