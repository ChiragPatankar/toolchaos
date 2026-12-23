"""The command line: commands, exit codes, CI gate and error messages."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from toolchaos import ClaudeAgent
from toolchaos.cli import main

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "inventory" / "scenarios.yaml"


def test_demo_runs_both_scripted_policies(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["demo", "--trials", "1", "--out", str(tmp_path), "-q"]) == 0
    out = capsys.readouterr().out
    assert out.count("toolchaos report") == 2
    assert "Resilience: careful " in out and " vs naive " in out
    data = json.loads((tmp_path / "careful" / "report.json").read_text())
    assert data["summary"]["total_runs"] == 18
    assert (tmp_path / "naive" / "report.md").exists()


def test_fail_under_gate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["demo", "--trials", "2", "--out", str(tmp_path), "-q", "--fail-under", "80"]
    assert main([*args, "--agent", "careful"]) == 0
    assert main([*args, "--agent", "naive"]) == 1
    assert "FAIL: naive resilience" in capsys.readouterr().err


def test_progress_symbols_go_to_stderr(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    main(["demo", "--agent", "naive", "--trials", "1", "--out", str(tmp_path)])
    err = capsys.readouterr().err
    assert ".=recovered" in err
    assert "C" in err.splitlines()[1]  # naive crashes on malformed output


def test_run_yaml_with_scripted_agent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        ["run", str(EXAMPLE), "--agent", "scripted", "--trials", "2", "--out", str(tmp_path), "-q"]
    )
    assert code == 0
    md = (tmp_path / "report.md").read_text()
    assert "stock-check" in md
    assert "toolchaos run" in md  # reproduce command recorded


def test_time_budget_option(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["--agent", "scripted", "--trials", "1", "--out", str(tmp_path), "-q"]
    assert main(["run", str(EXAMPLE), *args, "--time-budget", "600"]) == 0
    capsys.readouterr()
    with pytest.raises(SystemExit):
        main(["run", str(EXAMPLE), *args, "--time-budget", "0"])


def test_run_scripted_without_scripts_is_an_input_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "s.yaml"
    path.write_text(
        "tools: [toolchaos.demo.tools:lookup_order]\nscenarios: [{name: s, task: t, expected: x}]\n"
    )
    assert main(["run", str(path), "--agent", "scripted", "--out", str(tmp_path)]) == 2
    assert "needs a 'script' in: s" in capsys.readouterr().err


def test_bad_file_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", str(tmp_path / "missing.yaml")]) == 2
    assert "toolchaos: error: can't read" in capsys.readouterr().err


class _NoCredentials:
    class messages:
        @staticmethod
        def create(**kwargs: Any) -> None:
            raise TypeError("Could not resolve authentication method.")


def test_missing_credentials_exit_2_with_a_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(ClaudeAgent, "client", property(lambda self: _NoCredentials()))
    assert main(["demo", "--agent", "claude", "--trials", "1", "--out", str(tmp_path), "-q"]) == 2
    err = capsys.readouterr().err
    assert "the agent could not start" in err
    assert "ant auth login" in err and "ANTHROPIC_API_KEY" in err


def test_invalid_arguments_exit_2() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["demo", "--trials", "0"])
    assert exc.value.code == 2


def test_python_dash_m_and_version() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "toolchaos", "--version"], capture_output=True, text=True, check=True
    )
    assert proc.stdout.strip() == "toolchaos 0.1.0"


class _RecordingClient:
    """Answers every request with plain text and records the system prompt it was sent."""

    def __init__(self) -> None:
        self.systems: list[str] = []
        outer = self

        class messages:
            @staticmethod
            def create(**kwargs: Any) -> Any:
                from anthropic.types import Message

                outer.systems.append(kwargs["system"])
                return Message.model_validate(
                    {
                        "id": "msg_test",
                        "type": "message",
                        "role": "assistant",
                        "model": "test-model",
                        "content": [{"type": "text", "text": "Sorry, I couldn't complete that."}],
                        "stop_reason": "end_turn",
                        "stop_sequence": None,
                        "usage": {"input_tokens": 1, "output_tokens": 1},
                    }
                )

        self.messages = messages


def test_system_file_sets_the_model_agents_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    client = _RecordingClient()
    monkeypatch.setattr(ClaudeAgent, "client", property(lambda self: client))
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("  Retry once, then apologise.\n")
    args = ["--agent", "claude", "--trials", "1", "--out", str(tmp_path / "r"), "-q"]
    assert main(["demo", *args, "--system-file", str(prompt)]) == 0
    assert main(["run", str(EXAMPLE), *args, "--system-file", str(prompt)]) == 0
    capsys.readouterr()
    assert client.systems and set(client.systems) == {"Retry once, then apologise."}


def test_system_file_defaults_to_the_built_in_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from toolchaos.claude_agent import DEFAULT_SYSTEM

    client = _RecordingClient()
    monkeypatch.setattr(ClaudeAgent, "client", property(lambda self: client))
    args = ["--agent", "claude", "--trials", "1", "--out", str(tmp_path), "-q"]
    assert main(["run", str(EXAMPLE), *args]) == 0
    capsys.readouterr()
    assert set(client.systems) == {DEFAULT_SYSTEM}


def test_system_file_input_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    empty = tmp_path / "empty.txt"
    empty.write_text(" \n")
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("hello")
    out = ["--out", str(tmp_path), "-q"]
    assert main(["demo", "--agent", "claude", *out, "--system-file", str(empty)]) == 2
    assert "is empty" in capsys.readouterr().err
    assert main(["demo", *out, "--system-file", str(tmp_path / "missing.txt")]) == 2
    assert "only applies to --agent claude" in capsys.readouterr().err
    assert main(["demo", "--agent", "claude", *out, "--system-file", str(tmp_path / "no.txt")]) == 2
    assert "can't read" in capsys.readouterr().err
    scripted = ["run", str(EXAMPLE), "--agent", "scripted", *out]
    assert main([*scripted, "--system-file", str(prompt)]) == 2
    assert "only applies to --agent claude" in capsys.readouterr().err
