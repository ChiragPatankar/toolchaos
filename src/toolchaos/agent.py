"""What every agent under test implements, and the budget it runs under.

An agent gets a task, a list of (fault-injected) tools and a ``RunContext``.
It returns an ``AgentResult``. The runner never looks inside the agent; it
only sees the result, the exception (if any) and the fault log.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from .clock import Clock, FakeClock
from .injector import ChaosTool


class BudgetExceeded(BaseException):
    """The run went over its step or time budget.

    A ``BaseException`` (like ``KeyboardInterrupt``), not an ``Exception``, so an
    agent's own ``except Exception: retry`` cannot swallow it and loop forever.
    """

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(f"{kind} budget exceeded: {detail}")
        self.kind = kind
        self.detail = detail


@dataclass(frozen=True)
class Budget:
    """Limits for one run. ``max_steps`` counts tool calls; ``time_s`` is on the run's clock."""

    max_steps: int = 12
    time_s: float = 120.0


@dataclass
class RunContext:
    """Per-run state shared by the runner and the agent.

    The runner wraps every tool so each call ``tick()``s the budget; the agent
    doesn't have to cooperate for step and time limits to hold. Agents that
    spend time outside tools (an API call) report it with ``charge()``.
    """

    clock: Clock
    budget: Budget
    steps: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    transcript: list[dict[str, Any]] = field(default_factory=list)
    notes: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.started = self.clock.now()

    @property
    def elapsed_s(self) -> float:
        return self.clock.now() - self.started

    def check(self) -> None:
        if self.elapsed_s > self.budget.time_s:
            raise BudgetExceeded("time", f"{self.elapsed_s:.1f}s > {self.budget.time_s:g}s")

    def tick(self) -> None:
        """Count one tool call, then check both limits."""
        self.steps += 1
        if self.steps > self.budget.max_steps:
            raise BudgetExceeded("step", f"{self.steps} tool calls > {self.budget.max_steps}")
        self.check()

    def charge(self, seconds: float) -> None:
        """Account for real time spent outside the clock (e.g. a model API call).

        On a ``FakeClock`` (virtual time) this advances the clock so the time
        budget sees it; on a real clock the time has already passed.
        """
        if isinstance(self.clock, FakeClock):
            self.clock.advance(seconds)

    def add_usage(self, **tokens: int) -> None:
        for key, value in tokens.items():
            self.usage[key] = self.usage.get(key, 0) + value


@dataclass
class AgentResult:
    """What an agent produced. ``final_text`` is ``None`` if it produced no answer."""

    final_text: str | None
    stop_reason: str
    """end_turn, refusal, max_tokens, model_context_window_exceeded, scripted_end, ..."""
    model: str | None = None
    refusal: dict[str, Any] | None = None
    """For ``stop_reason == "refusal"``: ``{"category": ..., "explanation": ...}``."""


class Agent(Protocol):
    name: str

    def run(self, task: str, tools: Sequence[ChaosTool], ctx: RunContext) -> AgentResult: ...


class BudgetedTool(ChaosTool):
    """A ChaosTool that ticks the run's budget before every call."""

    def __init__(self, inner: ChaosTool, ctx: RunContext) -> None:
        super().__init__(inner.tool, inner.injector)
        self.ctx = ctx

    def __call__(self, **kwargs: Any) -> str:
        self.ctx.tick()
        try:
            return super().__call__(**kwargs)
        finally:
            # A timeout fault can push the run over its time budget; notice it
            # here rather than letting the agent carry on past the deadline.
            self.ctx.check()
