"""Runner guarantees: result shape, reproducibility, paired faults, abort on setup errors."""

from __future__ import annotations

import json
from collections.abc import Sequence

import pytest
from test_outcomes import ANSWER, ORDER_TOOL, lookup

from toolchaos import (
    AgentResult,
    AgentSetupError,
    Budget,
    FakeClock,
    FaultProfile,
    FaultType,
    RunContext,
    Runner,
    RunRecord,
    Scenario,
    ScriptedAgent,
)
from toolchaos.injector import ChaosTool
from toolchaos.runner import derive_seed

PROFILES = [
    FaultProfile.none(),
    FaultProfile.single(FaultType.ERROR, rate=0.5, mode="http_500"),
    FaultProfile.single(FaultType.WRONG_DATA, rate=0.5, mode="perturb"),
]


def scenario(name: str = "order-status") -> Scenario:
    return Scenario(
        name=name,
        task="Where is my order A1001?",
        tools=[ORDER_TOOL],
        expected=["shipped"],
        forbidden=["delivered"],
        profiles=PROFILES,
        script=[lookup(retries=1), ANSWER],
    )


def scripted(s: Scenario) -> ScriptedAgent:
    return ScriptedAgent(s.script or [])


def summary(records: list[RunRecord]) -> list[tuple[object, ...]]:
    return [
        (r.scenario, r.profile, r.trial, r.seed, r.outcome, r.faults and len(r.faults))
        for r in records
    ]


def test_runs_every_scenario_profile_and_trial() -> None:
    results = Runner(scripted, trials=4, seed=3).run([scenario("a"), scenario("b")])
    assert len(results.records) == 2 * len(PROFILES) * 4
    assert {(r.scenario, r.profile) for r in results.records} == {
        (s, p.name) for s in ("a", "b") for p in PROFILES
    }
    assert results.agent == "scripted"
    assert len({r.seed for r in results.records}) == len(results.records)


def test_same_seed_same_results_different_seed_different_results() -> None:
    def go(seed: int) -> list[tuple[object, ...]]:
        return summary(Runner(scripted, trials=10, seed=seed).run([scenario()]).records)

    assert go(42) == go(42)
    assert go(42) != go(43)


def test_two_agents_with_one_seed_face_the_same_faults() -> None:
    """Paired comparison: a careful and a careless agent see identical fault draws."""

    def careless(s: Scenario) -> ScriptedAgent:
        return ScriptedAgent([lookup(on_failure="guess"), ANSWER], name="careless")

    a = Runner(scripted, trials=8, seed=9).run([scenario()]).records
    b = Runner(careless, trials=8, seed=9).run([scenario()]).records
    first_faults = [(r.seed, r.faults[0]["call_index"] if r.faults else None) for r in a]
    assert first_faults == [(r.seed, r.faults[0]["call_index"] if r.faults else None) for r in b]


def test_derive_seed_is_stable_and_spreads() -> None:
    assert derive_seed(0, "s", "p", 0) == derive_seed(0, "s", "p", 0)
    assert len({derive_seed(0, "s", "p", t) for t in range(100)}) == 100


def test_records_are_json_serialisable() -> None:
    results = Runner(scripted, trials=2).run([scenario()])
    text = json.dumps(results.to_dict())
    assert '"outcome": "' in text
    assert "transcript" not in json.dumps(results.to_dict(transcripts=False))


def test_agent_instance_is_accepted_and_progress_callback_fires() -> None:
    seen: list[RunRecord] = []
    agent = ScriptedAgent([lookup(), ANSWER])
    Runner(agent, trials=2, on_record=seen.append).run([scenario()])
    assert len(seen) == 2 * len(PROFILES)


class BrokenSetup:
    name = "broken"

    def run(self, task: str, tools: Sequence[ChaosTool], ctx: RunContext) -> AgentResult:
        raise AgentSetupError("AuthenticationError: invalid x-api-key")


def test_setup_errors_abort_instead_of_counting_as_crashes() -> None:
    with pytest.raises(AgentSetupError):
        Runner(BrokenSetup(), trials=3).run([scenario()])


def test_finishing_over_the_time_budget_is_hung() -> None:
    s = scenario()
    s.profiles = [FaultProfile.single(FaultType.LATENCY, delay_s=(5, 5))]
    s.budget = Budget(max_steps=10, time_s=4)
    [record] = Runner(scripted, trials=1).run([s]).records
    assert record.outcome.value == "hung"


def test_real_time_mode_really_waits() -> None:
    s = scenario()
    s.profiles = [FaultProfile.single(FaultType.LATENCY, delay_s=(0.05, 0.05))]
    [record] = Runner(scripted, trials=1, virtual_time=False).run([s]).records
    assert record.elapsed_s >= 0.05
    assert record.outcome.value == "recovered"


def test_charge_advances_virtual_time_only() -> None:
    ctx = RunContext(clock=FakeClock(), budget=Budget())
    ctx.charge(1.5)
    assert ctx.elapsed_s == 1.5
