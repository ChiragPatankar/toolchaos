"""Built-in support-bot demo: fake tools, fake data, three scenarios, six fault profiles.

    from toolchaos.demo import run_demo
    results, summary, md, js = run_demo("careful", trials=5, seed=0)

``agent`` is ``"careful"`` or ``"naive"`` (scripted, no API key) or ``"claude"``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..agent import Agent
from ..claude_agent import DEFAULT_MODEL, ClaudeAgent
from ..judge import ClaudeJudge
from ..report import Summary, write_reports
from ..runner import AgentSource, Runner, RunRecord, RunResults, hard_timeout_for
from ..scenario import with_time_budget
from .scenarios import SCRIPTED_POLICIES, demo_profiles, demo_scenarios, scripted_agent
from .tools import demo_tools

__all__ = [
    "SCRIPTED_POLICIES",
    "demo_profiles",
    "demo_scenarios",
    "demo_tools",
    "run_demo",
    "scripted_agent",
]


def run_demo(
    agent: str = "careful",
    *,
    trials: int = 5,
    seed: int = 0,
    out_dir: str | Path = "toolchaos-report",
    model: str = DEFAULT_MODEL,
    effort: str | None = "medium",
    fallback: bool = False,
    judge: bool = False,
    judge_model: str | None = None,
    real_time: bool = False,
    time_budget: float | None = None,
    system: str | None = None,
    on_record: Callable[[RunRecord], None] | None = None,
    command: str | None = None,
) -> tuple[RunResults, Summary, Path, Path]:
    source: AgentSource
    if agent in SCRIPTED_POLICIES:
        source = scripted_agent(agent)
    elif agent == "claude":
        claude: Agent = ClaudeAgent(
            model,
            effort=effort,
            fallback=fallback,
            system=system,
        )
        source = claude
    else:
        raise ValueError(f"unknown agent {agent!r}; choose careful, naive or claude")
    if system is not None and agent != "claude":
        raise ValueError("system only applies to the claude agent")
    runner = Runner(
        source,
        trials=trials,
        seed=seed,
        judge=ClaudeJudge(judge_model or model) if judge else None,
        virtual_time=not real_time,
        hard_timeout_s=hard_timeout_for(time_budget),
        on_record=on_record,
    )
    scenarios = demo_scenarios()
    if time_budget is not None:
        scenarios = with_time_budget(scenarios, time_budget)
    results = runner.run(scenarios)
    summary, md_path, json_path = write_reports(results, out_dir, command=command)
    return results, summary, md_path, json_path
