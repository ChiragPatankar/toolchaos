"""The README can't drift from the code: every output and example in it is checked here.

If one of these fails after an intended change, regenerate the README section
from a real run; never edit the numbers by hand.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import toolchaos
from toolchaos import Answer, Call, ScriptedAgent
from toolchaos.cli import main

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")


def block(name: str) -> str:
    m = re.search(
        rf"<!-- begin:{name} -->\n```\w*\n(.*?)\n```\n<!-- end:{name} -->", README, re.DOTALL
    )
    assert m, f"README block {name!r} not found"
    return m.group(1)


def test_demo_output_and_example_run_match_a_real_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["demo", "-q"]) == 0
    assert capsys.readouterr().out.rstrip("\n") == block("demo-output")

    report = (tmp_path / "toolchaos-report" / "careful" / "report.md").read_text()
    section = report[report.index("## Example runs") : report.index("## How to read this")]
    assert section.rstrip("\n") == block("careful-example")


@pytest.mark.parametrize(
    ("name", "path"),
    [
        ("example-yaml", "examples/inventory/scenarios.yaml"),
        ("example-tools", "examples/inventory/inventory_tools.py"),
    ],
)
def test_example_files_match_readme(name: str, path: str) -> None:
    assert (ROOT / path).read_text().rstrip("\n") == block(name)


def test_qwen3_results_match_recorded_output() -> None:
    # A live model can't be re-run in CI, so the README must match the saved raw output.
    recorded = (ROOT / "results" / "qwen3-8b-ollama" / "output.txt").read_text()
    assert recorded.rstrip("\n") == block("qwen3-output")


def test_prompt_experiment_matches_saved_reports() -> None:
    # The README block, the saved comparison and the script's output on the saved
    # reports must all agree.
    import subprocess
    import sys

    results = ROOT / "results"
    exp = results / "qwen3-8b-prompt-experiment"
    out = subprocess.run(
        [
            sys.executable,
            str(ROOT / "experiments" / "prompt-retry" / "compare.py"),
            f"control={exp.relative_to(ROOT) / 'control' / 'report.json'}",
            f"retry-once={exp.relative_to(ROOT) / 'retry-once' / 'report.json'}",
            f"earlier-control={(results / 'qwen3-8b-ollama' / 'report.json').relative_to(ROOT)}",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    saved = (exp / "comparison.txt").read_text()
    assert out == saved
    assert saved.rstrip("\n") == block("prompt-experiment")
    prompt = (ROOT / "experiments" / "prompt-retry" / "retry-once.txt").read_text()
    assert prompt == (exp / "retry-once" / "system-prompt.txt").read_text()


def test_python_api_example_runs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = [
        Call("check_stock", {"sku": "SKU-42"}, save_as="stock", retries=1),
        Answer("{stock[in_stock]} units in stock."),
    ]
    monkeypatch.setattr(toolchaos, "ClaudeAgent", lambda: ScriptedAgent(script))
    exec(compile(block("python-api"), "README python-api", "exec"), {})
    out = capsys.readouterr().out
    assert "Resilience score: 100.0% (3 of 3 fault-injected runs" in out
