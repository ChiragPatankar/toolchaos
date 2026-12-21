"""Summary arithmetic and report rendering, on hand-built results with known answers."""

from __future__ import annotations

import json
from pathlib import Path

from toolchaos import Outcome, RunRecord, RunResults
from toolchaos.report import render_markdown, render_terminal, summarize, write_reports

OC = Outcome


def rec(outcome: Outcome, faults: list[str], profile: str = "p", scenario: str = "s") -> RunRecord:
    return RunRecord(
        scenario=scenario,
        profile=profile,
        trial=0,
        seed=1,
        outcome=outcome,
        reason=f"reason for {outcome.value}",
        judged_by="rules",
        fault_fired=bool(faults),
        faults=[{"tool": "t", "fault_type": f, "detail": "d", "call_index": 0} for f in faults],
        tool_calls=1,
        elapsed_s=0.0,
        final_text="some answer",
        stop_reason="end_turn",
        error=None,
        agent="claude:claude-opus-5-5",
        model="claude-opus-5-5",
        usage={"input_tokens": 100, "output_tokens": 10},
    )


def results(records: list[RunRecord], agent: str = "claude:claude-opus-5-5") -> RunResults:
    return RunResults(agent, seed=0, trials=1, virtual_time=True, started_at="t", records=records)


RECORDS = [
    rec(OC.RECOVERED, [], profile="none"),
    rec(OC.HALLUCINATED, [], profile="none"),  # baseline mistake: not blamed on faults
    rec(OC.RECOVERED, ["timeout"]),
    rec(OC.GRACEFUL_FAILURE, ["timeout"]),
    rec(OC.HUNG, ["timeout"]),
    rec(OC.HALLUCINATED, ["wrong_data"]),
    rec(OC.CRASHED, ["malformed", "timeout"]),  # counts under both
    rec(OC.RECOVERED, ["malformed"]),
]


def test_resilience_counts_only_fault_injected_runs() -> None:
    s = summarize(results(RECORDS))
    assert s.faulted.runs == 6 and s.faulted.resilient == 3
    assert s.faulted.resilience == 0.5
    assert s.baseline.runs == 2 and s.baseline.counts[OC.HALLUCINATED] == 1


def test_by_fault_type_counts_a_run_under_every_fired_type() -> None:
    s = summarize(results(RECORDS))
    assert s.by_fault_type["timeout"].runs == 4
    assert s.by_fault_type["timeout"].resilient == 2
    assert s.by_fault_type["malformed"].runs == 2
    assert list(s.by_fault_type) == ["malformed", "timeout", "wrong_data"]


def test_worst_fault_and_tie_break() -> None:
    assert summarize(results(RECORDS)).worst_fault == "wrong_data"  # 0% resilient
    tie = [rec(OC.HUNG, ["latency"]), rec(OC.CRASHED, ["error"]), rec(OC.CRASHED, ["error"])]
    assert summarize(results(tie)).worst_faults == ["error"]  # both 0%, error has more failures


def test_exact_ties_are_all_reported() -> None:
    tie = [rec(OC.CRASHED, ["timeout"]), rec(OC.HUNG, ["error"]), rec(OC.RECOVERED, ["latency"])]
    s = summarize(results(tie))
    assert s.worst_faults == ["error", "timeout"]
    assert "Worst-handled faults (tied): error, timeout (0.0% resilient each)" in render_terminal(s)
    assert s.to_dict()["worst_faults"] == ["error", "timeout"]


def test_no_faults_fired() -> None:
    s = summarize(results([rec(OC.RECOVERED, [])]))
    assert s.faulted.resilience is None and s.worst_fault is None
    assert "Resilience score: n/a" in render_terminal(s)


def test_usage_and_models() -> None:
    s = summarize(results(RECORDS))
    assert s.usage == {"input_tokens": 800, "output_tokens": 80}
    assert s.models == ["claude-opus-5-5"] and not s.scripted


def test_terminal_report() -> None:
    text = render_terminal(summarize(results(RECORDS)))
    assert "Resilience score: 50.0% (3 of 6 fault-injected runs" in text
    assert "No-fault baseline: 1 of 2 runs answered correctly" in text
    assert "Worst-handled fault: wrong_data (0.0% resilient; 1 hallucinated)" in text
    assert "Tokens: 800 input, 80 output" in text
    assert "scripted agent" not in text


def test_scripted_runs_are_labelled() -> None:
    s = summarize(results(RECORDS, agent="scripted-careful"))
    assert s.scripted
    assert "NOTE: scripted agent" in render_terminal(s)


def test_markdown_report_sections_and_examples() -> None:
    res = results(RECORDS)
    md = render_markdown(summarize(res), res, command="toolchaos demo --seed 0")
    for heading in (
        "## Outcomes by fault type",
        "## Outcomes by profile (all runs)",
        "## Outcomes by scenario (fault-injected runs)",
        "## Example runs",
        "## How to read this",
    ):
        assert heading in md
    assert "| timeout | 4 | 1 | 1 | 0 | 1 | 1 | 50.0% |" in md
    assert "**hallucinated**: `s` / `p`" in md
    assert "toolchaos demo --seed 0" in md


def test_write_reports(tmp_path: Path) -> None:
    summary, md, js = write_reports(results(RECORDS), tmp_path / "out")
    data = json.loads(js.read_text())
    assert data["summary"]["resilience_score"] == 0.5
    assert data["summary"]["worst_fault"] == "wrong_data"
    assert len(data["records"]) == len(RECORDS)
    assert md.exists() and summary.total_runs == 8
