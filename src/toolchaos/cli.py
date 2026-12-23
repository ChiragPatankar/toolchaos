"""Command line: ``toolchaos demo`` and ``toolchaos run <scenarios.yaml>``.

Exit codes: 0 success; 1 resilience below ``--fail-under``; 2 bad input or
an agent that can't start (e.g. no credentials); 130 interrupted.
"""

from __future__ import annotations

import argparse
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from . import __version__
from .classify import Outcome
from .claude_agent import DEFAULT_MODEL, AgentSetupError, ClaudeAgent
from .demo import run_demo
from .faults import ProfileError
from .judge import ClaudeJudge
from .loader import ScenarioFileError, load_scenarios
from .report import Summary, pct, render_terminal, write_reports
from .runner import AgentSource, Runner, RunRecord, hard_timeout_for
from .scenario import Scenario, with_time_budget
from .scripted import ScriptedAgent

EFFORTS = ("low", "medium", "high", "xhigh", "max", "none")
SYMBOLS = {
    Outcome.RECOVERED: ".",
    Outcome.GRACEFUL_FAILURE: "g",
    Outcome.HALLUCINATED: "H",
    Outcome.CRASHED: "C",
    Outcome.HUNG: "T",
}
CREDENTIALS_HINT = (
    "Claude runs need Anthropic credentials: run `ant auth login`, or set ANTHROPIC_API_KEY.\n"
    "To try toolchaos without a key, run `toolchaos demo` (scripted agents)."
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="toolchaos",
        description="Chaos testing for LLM agents: inject tool failures and measure "
        "how the agent handles them.",
    )
    parser.add_argument("--version", action="version", version=f"toolchaos {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--trials", type=_positive_int, default=5, help="runs per scenario and profile (default 5)"
    )
    common.add_argument(
        "--seed", type=int, default=0, help="base seed; same seed, same faults (default 0)"
    )
    common.add_argument(
        "--model", default=DEFAULT_MODEL, help=f"Claude model (default {DEFAULT_MODEL})"
    )
    common.add_argument(
        "--effort",
        choices=EFFORTS,
        default="medium",
        help="output_config.effort; 'none' omits it (default medium)",
    )
    common.add_argument(
        "--fallback",
        action="store_true",
        help="opt in to the server-side refusal fallback (off: it would measure another model)",
    )
    common.add_argument(
        "--judge",
        action="store_true",
        help="use an LLM judge for graceful-vs-hallucinated (needs credentials)",
    )
    common.add_argument("--judge-model", default=None, help="model for --judge (default: --model)")
    common.add_argument(
        "--out", default="toolchaos-report", help="output folder for report.md and report.json"
    )
    common.add_argument(
        "--real-time",
        action="store_true",
        help="really wait out injected delays (default: virtual time)",
    )
    common.add_argument(
        "--fail-under",
        type=float,
        default=None,
        metavar="PCT",
        help="exit 1 if the resilience score is below PCT (0-100)",
    )
    common.add_argument(
        "--time-budget",
        type=_positive_float,
        default=None,
        metavar="SECONDS",
        help="time budget per run, including the model's own response time "
        "(default: the scenario's, 120 for the demo); raise it for slow local models",
    )
    common.add_argument(
        "--system-file",
        type=Path,
        default=None,
        metavar="PATH",
        help="read the model agent's system prompt from PATH (default: the built-in "
        "support prompt); use it to compare prompts on the same faults",
    )
    common.add_argument("-q", "--quiet", action="store_true", help="no progress output")

    demo = sub.add_parser(
        "demo",
        parents=[common],
        help="run the built-in support-bot demo",
        description="Run the built-in support-bot demo: 3 scenarios x 6 fault profiles. "
        "'scripted' (default) runs the careful and naive scripted agents, no API key needed.",
    )
    demo.add_argument(
        "--agent", choices=("scripted", "careful", "naive", "claude"), default="scripted"
    )
    demo.set_defaults(func=cmd_demo)

    run = sub.add_parser(
        "run",
        parents=[common],
        help="run scenarios from a YAML file",
        description="Run the scenarios in a YAML file. The file imports the Python tools it "
        "names, so only run files you trust.",
    )
    run.add_argument("scenarios", type=Path, help="path to a scenarios YAML file")
    run.add_argument(
        "--agent",
        choices=("claude", "scripted"),
        default="claude",
        help="claude (default), or each scenario's script",
    )
    run.set_defaults(func=cmd_run)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(argv)
    args.command_line = "toolchaos " + shlex.join(argv)
    try:
        return int(args.func(args))
    except (ScenarioFileError, ProfileError) as exc:
        print(f"toolchaos: error: {exc}", file=sys.stderr)
        return 2
    except AgentSetupError as exc:
        print(f"toolchaos: the agent could not start: {exc}\n{CREDENTIALS_HINT}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\ntoolchaos: interrupted", file=sys.stderr)
        return 130


# -- commands ------------------------------------------------------------------------


def cmd_demo(args: argparse.Namespace) -> int:
    system = _system_prompt(args, model_agent=args.agent == "claude")
    agents = ["careful", "naive"] if args.agent == "scripted" else [args.agent]
    summaries: list[tuple[str, Summary]] = []
    for name in agents:
        out = Path(args.out) / name if len(agents) > 1 else Path(args.out)
        progress = _Progress(sys.stderr, enabled=not args.quiet, label=name)
        _, summary, md, js = run_demo(
            name,
            trials=args.trials,
            seed=args.seed,
            out_dir=out,
            model=args.model,
            effort=_effort(args.effort),
            fallback=args.fallback,
            judge=args.judge,
            judge_model=args.judge_model,
            real_time=args.real_time,
            time_budget=args.time_budget,
            system=system,
            on_record=progress,
            command=args.command_line,
        )
        progress.done()
        _print_summary(summary, md, js)
        summaries.append((name, summary))
    if len(summaries) > 1:
        line = " vs ".join(f"{n} {pct(s.faulted.resilience)}" for n, s in summaries)
        print(f"Resilience: {line}")
    return _gate(args.fail_under, summaries)


def cmd_run(args: argparse.Namespace) -> int:
    system = _system_prompt(args, model_agent=args.agent == "claude")
    scenarios = load_scenarios(args.scenarios)
    if args.time_budget is not None:
        scenarios = with_time_budget(scenarios, args.time_budget)
    agent: AgentSource
    if args.agent == "scripted":
        missing = [s.name for s in scenarios if not s.script]
        if missing:
            raise ScenarioFileError(f"--agent scripted needs a 'script' in: {', '.join(missing)}")
        agent = _scripted_from_file
    else:
        agent = ClaudeAgent(
            args.model,
            effort=_effort(args.effort),
            fallback=args.fallback,
            system=system,
        )
    progress = _Progress(sys.stderr, enabled=not args.quiet, label=args.scenarios.name)
    runner = Runner(
        agent,
        trials=args.trials,
        seed=args.seed,
        judge=ClaudeJudge(args.judge_model or args.model) if args.judge else None,
        virtual_time=not args.real_time,
        hard_timeout_s=hard_timeout_for(args.time_budget),
        on_record=progress,
    )
    results = runner.run(scenarios)
    progress.done()
    summary, md, js = write_reports(results, args.out, command=args.command_line)
    _print_summary(summary, md, js)
    return _gate(args.fail_under, [(args.scenarios.name, summary)])


# -- helpers -------------------------------------------------------------------------


def _scripted_from_file(scenario: Scenario) -> ScriptedAgent:
    return ScriptedAgent(scenario.script or [], name="scripted-file")


class _Progress:
    """Prints one symbol per run to stderr, like pytest's dots."""

    def __init__(self, stream: TextIO, *, enabled: bool, label: str) -> None:
        self.stream = stream
        self.enabled = enabled
        self.count = 0
        if enabled:
            legend = "  ".join(f"{sym}={o.value}" for o, sym in SYMBOLS.items())
            print(f"{label}: {legend}", file=stream)

    def __call__(self, record: RunRecord) -> None:
        self.count += 1
        if self.enabled:
            print(
                SYMBOLS[record.outcome],
                end="\n" if self.count % 60 == 0 else "",
                file=self.stream,
                flush=True,
            )

    def done(self) -> None:
        if self.enabled and self.count % 60:
            print(file=self.stream)


def _print_summary(summary: Summary, md: Path, js: Path) -> None:
    print(render_terminal(summary))
    print(f"Reports: {md}  {js}\n")


def _gate(threshold: float | None, summaries: list[tuple[str, Summary]]) -> int:
    if threshold is None:
        return 0
    failed = [
        (name, s)
        for name, s in summaries
        if s.faulted.resilience is not None and s.faulted.resilience * 100 < threshold
    ]
    for name, s in failed:
        print(
            f"FAIL: {name} resilience {pct(s.faulted.resilience)} is below {threshold:g}%",
            file=sys.stderr,
        )
    return 1 if failed else 0


def _system_prompt(args: argparse.Namespace, *, model_agent: bool) -> str | None:
    """The text of ``--system-file``, or None for the built-in prompt."""
    if args.system_file is None:
        return None
    if not model_agent:
        raise ScenarioFileError("--system-file only applies to --agent claude")
    try:
        text: str = args.system_file.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ScenarioFileError(f"can't read {args.system_file}: {exc.strerror}") from exc
    if not text:
        raise ScenarioFileError(f"{args.system_file} is empty")
    return text


def _effort(value: str) -> str | None:
    return None if value == "none" else value


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _positive_float(text: str) -> float:
    value = float(text)
    if not value > 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return value


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
