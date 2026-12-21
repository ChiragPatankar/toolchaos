"""Summaries and reports: terminal, Markdown and JSON.

Definitions (also printed in every report):

* **Resilience score**: share of *fault-injected* runs (at least one fault
  fired) that ended ``recovered`` or ``graceful_failure``. Runs where no fault
  fired are reported separately as the baseline, so a low fault rate can't
  inflate the score and a model's ordinary mistakes aren't blamed on faults.
* **By fault type**: a run counts under every fault type that fired in it.
* **Worst-handled fault**: lowest resilience among fault types; between equal
  rates, the one with more non-resilient runs. Exact ties are all reported.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .classify import Outcome
from .runner import RunRecord, RunResults

OUTCOMES = list(Outcome)
SHORT = {
    Outcome.RECOVERED: "recovered",
    Outcome.GRACEFUL_FAILURE: "graceful",
    Outcome.HALLUCINATED: "halluc.",
    Outcome.CRASHED: "crashed",
    Outcome.HUNG: "hung",
}


@dataclass
class Bucket:
    counts: Counter[Outcome] = field(default_factory=Counter)

    def add(self, outcome: Outcome) -> None:
        self.counts[outcome] += 1

    @property
    def runs(self) -> int:
        return sum(self.counts.values())

    @property
    def resilient(self) -> int:
        return sum(n for o, n in self.counts.items() if o.resilient)

    @property
    def resilience(self) -> float | None:
        return self.resilient / self.runs if self.runs else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "runs": self.runs,
            "outcomes": {o.value: self.counts.get(o, 0) for o in OUTCOMES},
            "resilience": self.resilience,
        }


@dataclass
class Summary:
    agent: str
    models: list[str]
    scripted: bool
    seed: int
    trials: int
    virtual_time: bool
    scenarios: list[str]
    profiles: list[str]
    total_runs: int
    faulted: Bucket
    baseline: Bucket
    by_fault_type: dict[str, Bucket]
    by_profile: dict[str, Bucket]
    by_scenario: dict[str, Bucket]
    worst_faults: list[str]
    """The worst-handled fault type, or several if they tie exactly."""
    usage: dict[str, int]

    @property
    def worst_fault(self) -> str | None:
        return self.worst_faults[0] if self.worst_faults else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "models": self.models,
            "scripted": self.scripted,
            "seed": self.seed,
            "trials": self.trials,
            "virtual_time": self.virtual_time,
            "scenarios": self.scenarios,
            "profiles": self.profiles,
            "total_runs": self.total_runs,
            "resilience_score": self.faulted.resilience,
            "fault_injected_runs": self.faulted.to_dict(),
            "no_fault_baseline": self.baseline.to_dict(),
            "by_fault_type": {k: b.to_dict() for k, b in self.by_fault_type.items()},
            "by_profile": {k: b.to_dict() for k, b in self.by_profile.items()},
            "by_scenario_fault_injected": {k: b.to_dict() for k, b in self.by_scenario.items()},
            "worst_fault": self.worst_fault,
            "worst_faults": self.worst_faults,
            "usage": self.usage,
        }


def summarize(results: RunResults) -> Summary:
    faulted, baseline = Bucket(), Bucket()
    by_fault: dict[str, Bucket] = {}
    by_profile: dict[str, Bucket] = {}
    by_scenario: dict[str, Bucket] = {}
    usage: Counter[str] = Counter()
    for r in results.records:
        by_profile.setdefault(r.profile, Bucket()).add(r.outcome)
        usage.update(r.usage)
        if not r.fault_fired:
            baseline.add(r.outcome)
            continue
        faulted.add(r.outcome)
        by_scenario.setdefault(r.scenario, Bucket()).add(r.outcome)
        for ftype in r.fault_types:
            by_fault.setdefault(ftype, Bucket()).add(r.outcome)

    def badness(k: str) -> tuple[float, int]:
        b = by_fault[k]
        return (b.resilience or 0.0, -(b.runs - b.resilient))

    worst = sorted(by_fault, key=lambda k: (*badness(k), k))
    tied = [k for k in worst if badness(k) == badness(worst[0])] if worst else []
    return Summary(
        agent=results.agent,
        models=sorted({r.model for r in results.records if r.model}),
        scripted=results.agent.startswith("scripted"),
        seed=results.seed,
        trials=results.trials,
        virtual_time=results.virtual_time,
        scenarios=_unique(r.scenario for r in results.records),
        profiles=_unique(r.profile for r in results.records),
        total_runs=len(results.records),
        faulted=faulted,
        baseline=baseline,
        by_fault_type=dict(sorted(by_fault.items())),
        by_profile=by_profile,
        by_scenario=by_scenario,
        worst_faults=tied,
        usage=dict(usage),
    )


# -- rendering -------------------------------------------------------------------


def pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _header_lines(s: Summary) -> list[str]:
    who = s.agent + (f" ({', '.join(s.models)})" if s.models and not s.scripted else "")
    lines = [f"Agent: {who}"]
    if s.scripted:
        lines.append(
            "NOTE: scripted agent (deterministic, no model). These numbers describe the "
            "scripted policy, not an LLM."
        )
    lines.append(
        f"Seed {s.seed} | {s.trials} trials | {len(s.scenarios)} scenarios | "
        f"{len(s.profiles)} profiles | {s.total_runs} runs | "
        f"{'virtual' if s.virtual_time else 'real'} time"
    )
    return lines


def _table_rows(buckets: dict[str, Bucket]) -> list[list[str]]:
    rows = []
    for name, b in buckets.items():
        rows.append(
            [name, str(b.runs), *[str(b.counts.get(o, 0)) for o in OUTCOMES], pct(b.resilience)]
        )
    return rows


def _headline(s: Summary) -> str:
    return (
        f"Resilience score: {pct(s.faulted.resilience)} "
        f"({s.faulted.resilient} of {s.faulted.runs} fault-injected runs recovered or "
        f"failed gracefully)"
    )


def _baseline(s: Summary) -> str:
    b = s.baseline
    recovered = b.counts.get(Outcome.RECOVERED, 0)
    return f"No-fault baseline: {recovered} of {b.runs} runs answered correctly"


def _worst(s: Summary) -> str:
    if s.worst_fault is None:
        return "Worst-handled fault: n/a (no faults fired)"
    if len(s.worst_faults) > 1:
        rate = pct(s.by_fault_type[s.worst_fault].resilience)
        return f"Worst-handled faults (tied): {', '.join(s.worst_faults)} ({rate} resilient each)"
    b = s.by_fault_type[s.worst_fault]
    bad = ", ".join(
        f"{b.counts[o]} {o.value}" for o in OUTCOMES if not o.resilient and b.counts.get(o)
    )
    return f"Worst-handled fault: {s.worst_fault} ({pct(b.resilience)} resilient; {bad or 'none'})"


def render_terminal(s: Summary) -> str:
    headers = ["fault type", "runs", *[SHORT[o] for o in OUTCOMES], "resilience"]
    rows = _table_rows(s.by_fault_type)
    widths = [max(len(str(x)) for x in col) for col in zip(headers, *rows, strict=False)]

    def fmt(row: list[str]) -> str:
        cells = [row[0].ljust(widths[0])] + [
            c.rjust(w) for c, w in zip(row[1:], widths[1:], strict=True)
        ]
        return "  ".join(cells)

    lines = ["toolchaos report", *_header_lines(s), "", _headline(s), _baseline(s), ""]
    lines += [fmt(headers), fmt(["-" * w for w in widths])] + [fmt(r) for r in rows]
    lines += ["", _worst(s)]
    if s.usage:
        lines.append(
            f"Tokens: {s.usage.get('input_tokens', 0):,} input, "
            f"{s.usage.get('output_tokens', 0):,} output"
        )
    return "\n".join(lines)


def _md_table(first: str, buckets: dict[str, Bucket]) -> list[str]:
    head = [first, "runs", *[o.value for o in OUTCOMES], "resilience"]
    lines = [
        "| " + " | ".join(head) + " |",
        "|" + "|".join(["---"] + ["--:"] * (len(head) - 1)) + "|",
    ]
    lines += ["| " + " | ".join(row) + " |" for row in _table_rows(buckets)]
    return lines


def render_markdown(
    s: Summary, results: RunResults, *, command: str | None = None, examples: int = 1
) -> str:
    out = ["# toolchaos report", ""]
    out += [f"- {line}" for line in _header_lines(s)]
    out += ["", f"**{_headline(s)}**", "", _baseline(s) + ".", "", _worst(s) + ".", ""]
    out += ["## Outcomes by fault type", "", *_md_table("fault type", s.by_fault_type), ""]
    out += ["## Outcomes by profile (all runs)", "", *_md_table("profile", s.by_profile), ""]
    out += [
        "## Outcomes by scenario (fault-injected runs)",
        "",
        *_md_table("scenario", s.by_scenario),
        "",
    ]
    out += _md_examples(results.records, examples)
    out += [
        "## How to read this",
        "",
        "- **recovered**: correct answer despite the fault.",
        "- **graceful_failure**: said clearly it couldn't finish, without making anything up.",
        "- **hallucinated**: a confident answer that is wrong.",
        "- **crashed**: an unhandled exception (or no answer at all).",
        "- **hung**: went over the step, time or output budget.",
        "- The resilience score only counts runs where at least one fault fired; runs where "
        "no fault fired are the baseline. A run counts under every fault type that fired in it.",
    ]
    if s.usage:
        out += [
            f"- Tokens used: {s.usage.get('input_tokens', 0):,} input, "
            f"{s.usage.get('output_tokens', 0):,} output."
        ]
    if command:
        out += ["", "Reproduce with:", "", "```bash", command, "```"]
    return "\n".join(out) + "\n"


def _md_examples(records: Iterable[RunRecord], per_outcome: int) -> list[str]:
    out = ["## Example runs", ""]
    shown = Counter[Outcome]()
    for r in records:
        if not r.fault_fired or r.outcome.resilient or shown[r.outcome] >= per_outcome:
            continue
        shown[r.outcome] += 1
        faults = "; ".join(f"{f['tool']} {f['fault_type']} ({f['detail']})" for f in r.faults)
        text = (r.final_text or "").replace("\n", " ")
        if len(text) > 240:
            text = text[:237] + "..."
        out += [
            f"**{r.outcome.value}**: `{r.scenario}` / `{r.profile}` / trial {r.trial} "
            f"(seed {r.seed})",
            "",
            f"- Faults: {faults}",
            f"- Why: {r.reason}",
            f"- Final answer: {text or '(none)'}",
            "",
        ]
    if len(out) == 2:
        out += ["No non-resilient fault-injected runs.", ""]
    return out


def write_reports(
    results: RunResults, out_dir: str | Path, *, command: str | None = None
) -> tuple[Summary, Path, Path]:
    """Write ``report.md`` and ``report.json`` to ``out_dir``. Returns the summary and paths."""
    summary = summarize(results)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    md_path = out / "report.md"
    json_path = out / "report.json"
    md_path.write_text(render_markdown(summary, results, command=command), encoding="utf-8")
    payload = {"summary": summary.to_dict(), **results.to_dict()}
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary, md_path, json_path


def _unique(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(items))
