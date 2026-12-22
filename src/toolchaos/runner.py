"""Run every scenario N times under every fault profile and classify each run.

Each run gets a fresh injector, clock and budget, and a seed derived from
``(base seed, scenario, profile, trial)``. Two consequences:

* A whole report is reproducible from one ``--seed``.
* Two agents run with the same seed face *the same faults on the same calls*
  (the 2nd ``lookup_order`` call of trial 3 fails for both), so comparing
  models or prompts is a fair, paired comparison.

Time is virtual by default (a ``FakeClock``): injected delays and timeouts
advance the clock instantly, and real model-call time is added with
``RunContext.charge``. A 60 s timeout fault therefore costs nothing in wall
time but still counts against the run's time budget. ``virtual_time=False``
makes everything really wait.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from .agent import Agent, AgentResult, BudgetedTool, BudgetExceeded, RunContext
from .classify import Outcome, classify
from .claude_agent import AgentSetupError
from .clock import Clock, FakeClock, RealClock
from .faults import FaultProfile
from .injector import FaultInjector
from .judge import Judge
from .scenario import Scenario

AgentSource = Agent | Callable[[Scenario], Agent]


@dataclass
class RunRecord:
    scenario: str
    profile: str
    trial: int
    seed: int
    outcome: Outcome
    reason: str
    judged_by: str
    fault_fired: bool
    faults: list[dict[str, Any]]
    tool_calls: int
    elapsed_s: float
    final_text: str | None
    stop_reason: str | None
    error: str | None
    agent: str
    model: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    refusal: dict[str, Any] | None = None
    transcript: list[dict[str, Any]] = field(default_factory=list)

    @property
    def fault_types(self) -> list[str]:
        return sorted({f["fault_type"] for f in self.faults})

    def to_dict(self, *, transcript: bool = True) -> dict[str, Any]:
        d = asdict(self)
        d["outcome"] = self.outcome.value
        if not transcript:
            d.pop("transcript")
        return d


@dataclass
class RunResults:
    agent: str
    seed: int
    trials: int
    virtual_time: bool
    started_at: str
    records: list[RunRecord] = field(default_factory=list)

    def to_dict(self, *, transcripts: bool = True) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "seed": self.seed,
            "trials": self.trials,
            "virtual_time": self.virtual_time,
            "started_at": self.started_at,
            "records": [r.to_dict(transcript=transcripts) for r in self.records],
        }


def hard_timeout_for(time_budget_s: float | None) -> float:
    """The wall-clock watchdog for a run: 600 s, or twice a larger time budget."""
    return max(600.0, 2 * time_budget_s) if time_budget_s else 600.0


def derive_seed(base: int, scenario: str, profile: str, trial: int) -> int:
    digest = hashlib.sha256(f"{base}|{scenario}|{profile}|{trial}".encode()).digest()
    return int.from_bytes(digest[:4], "big")


class Runner:
    """Args:
    agent: An agent, or a function returning one per scenario (``ScriptedAgent``
        needs a different script per scenario).
    trials: Runs per (scenario, profile).
    seed: Base seed for the whole run.
    judge: Optional LLM judge for graceful-vs-hallucinated.
    virtual_time: Use a ``FakeClock`` (default) instead of really waiting.
    hard_timeout_s: Real wall-clock limit per run, for an agent that blocks
        somewhere the budget can't see. The run is abandoned and marked ``hung``.
    on_record: Called after each run (progress output).
    """

    def __init__(
        self,
        agent: AgentSource,
        *,
        trials: int = 5,
        seed: int = 0,
        judge: Judge | None = None,
        virtual_time: bool = True,
        hard_timeout_s: float = 600.0,
        on_record: Callable[[RunRecord], None] | None = None,
    ) -> None:
        if trials < 1:
            raise ValueError("trials must be >= 1")
        self.agent = agent
        self.trials = trials
        self.seed = seed
        self.judge = judge
        self.virtual_time = virtual_time
        self.hard_timeout_s = hard_timeout_s
        self.on_record = on_record

    def run(self, scenarios: Iterable[Scenario]) -> RunResults:
        scenarios = list(scenarios)
        results = RunResults(
            agent=self._agent_name(scenarios),
            seed=self.seed,
            trials=self.trials,
            virtual_time=self.virtual_time,
            started_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        for scenario in scenarios:
            for profile in scenario.profiles:
                for trial in range(self.trials):
                    record = self.run_one(scenario, profile, trial)
                    results.records.append(record)
                    if self.on_record is not None:
                        self.on_record(record)
        return results

    def run_one(self, scenario: Scenario, profile: FaultProfile, trial: int) -> RunRecord:
        seed = derive_seed(self.seed, scenario.name, profile.name, trial)
        clock: Clock = FakeClock() if self.virtual_time else RealClock()
        injector = FaultInjector(profile, seed=seed, clock=clock)
        ctx = RunContext(clock=clock, budget=scenario.budget)
        tools = [BudgetedTool(injector.wrap(t), ctx) for t in scenario.tools]
        agent = self._agent_for(scenario)

        result, error = self._run_with_watchdog(agent, scenario.task, tools, ctx)
        if error is None and ctx.elapsed_s > scenario.budget.time_s:
            error = BudgetExceeded("time", f"{ctx.elapsed_s:.1f}s > {scenario.budget.time_s:g}s")

        verdict = classify(
            scenario, result, error, fault_fired=injector.log.fault_fired, judge=self.judge
        )
        return RunRecord(
            scenario=scenario.name,
            profile=profile.name,
            trial=trial,
            seed=seed,
            outcome=verdict.outcome,
            reason=verdict.reason,
            judged_by=verdict.judged_by,
            fault_fired=injector.log.fault_fired,
            faults=[e.to_dict() for e in injector.log.events],
            tool_calls=len(injector.log.calls),
            elapsed_s=round(ctx.elapsed_s, 3),
            final_text=result.final_text if result else None,
            stop_reason=result.stop_reason if result else None,
            error=f"{type(error).__name__}: {error}" if error else None,
            agent=agent.name,
            model=result.model if result else None,
            usage=dict(ctx.usage),
            refusal=result.refusal if result else None,
            transcript=list(ctx.transcript),
        )

    def _run_with_watchdog(
        self, agent: Agent, task: str, tools: Sequence[BudgetedTool], ctx: RunContext
    ) -> tuple[AgentResult | None, BaseException | None]:
        box: dict[str, Any] = {}

        def target() -> None:
            try:
                box["result"] = agent.run(task, tools, ctx)
            except BaseException as exc:
                box["error"] = exc

        worker = threading.Thread(target=target, daemon=True, name=f"toolchaos-run-{agent.name}")
        worker.start()
        worker.join(self.hard_timeout_s)
        if worker.is_alive():
            return None, BudgetExceeded(
                "wall-clock", f"run still going after {self.hard_timeout_s:g}s"
            )
        error = box.get("error")
        if isinstance(error, AgentSetupError | KeyboardInterrupt):
            raise error  # configuration problem: stop everything, don't record a crash
        return box.get("result"), error

    def _agent_for(self, scenario: Scenario) -> Agent:
        if callable(self.agent) and not hasattr(self.agent, "run"):
            return self.agent(scenario)
        return self.agent  # type: ignore[return-value]

    def _agent_name(self, scenarios: Sequence[Scenario]) -> str:
        if scenarios:
            return self._agent_for(scenarios[0]).name
        return getattr(self.agent, "name", "agent")
