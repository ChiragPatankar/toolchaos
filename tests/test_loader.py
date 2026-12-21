"""YAML scenario files and signature-based schemas."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from toolchaos import Answer, Call
from toolchaos.loader import ScenarioFileError, load_scenarios
from toolchaos.schema import schema_from_signature

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "inventory" / "scenarios.yaml"


def test_example_file_loads() -> None:
    [s] = load_scenarios(EXAMPLE)
    assert s.name == "stock-check"
    assert [p.name for p in s.profiles] == ["none", "first-call-fails", "slow", "wrong-count"]
    [tool] = s.tools
    assert tool.name == "check_stock"
    assert tool.input_schema == {
        "type": "object",
        "properties": {"sku": {"type": "string"}},
        "required": ["sku"],
        "additionalProperties": False,
    }
    assert tool.description.startswith("Return how many units")
    assert isinstance(s.script[0], Call) and s.script[0].require == ("in_stock",)  # type: ignore[index]
    assert isinstance(s.script[-1], Answer)  # type: ignore[index]


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "s.yaml"
    path.write_text(text)
    return path


BASE = """
tools:
  - toolchaos.demo.tools:lookup_order
scenarios:
  - name: s
    task: t
    expected: shipped
"""


def test_defaults_profiles_tools_and_budget(tmp_path: Path) -> None:
    [s] = load_scenarios(write(tmp_path, BASE))
    assert [p.name for p in s.profiles] == ["none"]
    assert [t.name for t in s.tools] == ["lookup_order"]
    assert s.budget.max_steps == 12 and s.script is None


def test_tool_mapping_overrides(tmp_path: Path) -> None:
    text = """
tools:
  - function: toolchaos.demo.tools:lookup_order
    name: orders
    description: Find an order.
    deadline_s: 3
    wrong_data: toolchaos.demo.tools:wrong_order
budget: {max_steps: 4, time_s: 30}
scenarios:
  - {name: s, task: t, expected: [shipped], budget: {time_s: 10}}
"""
    [s] = load_scenarios(write(tmp_path, text))
    [tool] = s.tools
    assert (tool.name, tool.description, tool.deadline_s) == ("orders", "Find an order.", 3.0)
    assert tool.wrong_data is not None
    assert (s.budget.max_steps, s.budget.time_s) == (4, 10.0)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("tools: []\nscenarios: []\nextra: 1", "unknown key(s) ['extra']"),
        ("tools: []", "missing required key 'scenarios'"),
        ("tools: [nope]\nscenarios: []", "expected 'module:function'"),
        ("tools: ['no_such_module_xyz:f']\nscenarios: []", "can't import 'no_such_module_xyz'"),
        ("tools: ['toolchaos.demo.tools:missing']\nscenarios: []", "has no attribute 'missing'"),
        ("tools: ['toolchaos.demo.tools:ORDERS']\nscenarios: []", "is not callable"),
        (
            BASE.replace("expected: shipped", "expected: shipped\n    tools: [x]"),
            "unknown tool(s) ['x']",
        ),
        (
            BASE.replace("expected: shipped", "expected: shipped\n    profiles: [p]"),
            "unknown profile(s) ['p']",
        ),
        (BASE + "profiles:\n  - {name: none}\n", "duplicate or reserved name 'none'"),
        (
            BASE + "profiles:\n  - {name: p, faults: [{type: boom, rate: 1}]}\n",
            "profiles[0]: profile 'p': unknown fault type",
        ),
        (
            BASE + "profiles:\n  - {name: p, faults: [{type: error, rate: 1, tools: [x]}]}\n",
            "unknown tool(s) ['x']",
        ),
        (BASE + "budget: {max_steps: 0}\n", "max_steps: must be a positive integer"),
        (
            BASE.replace(
                "expected: shipped", "expected: shipped\n    script: [{call: lookup_order}]"
            ),
            "must end with an 'answer' step",
        ),
        (
            BASE.replace(
                "expected: shipped",
                "expected: shipped\n    script: [{call: lookup_order, retries: -1}, {answer: x}]",
            ),
            "retries: must be",
        ),
        (
            BASE.replace(
                "expected: shipped", "expected: shipped\n    script: [{call: other}, {answer: x}]"
            ),
            "calls unknown tool 'other'",
        ),
        (
            BASE
            + "scenarios: [{name: s, task: t, expected: x}, {name: s, task: t, expected: x}]\n",
            "same name",
        ),
        ("tools: [\n", "not valid YAML"),
    ],
)
def test_invalid_files_say_what_is_wrong(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ScenarioFileError) as exc:
        load_scenarios(write(tmp_path, text))
    assert message in str(exc.value)
    assert "s.yaml" in str(exc.value)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ScenarioFileError, match="can't read"):
        load_scenarios(tmp_path / "nope.yaml")


def test_tools_next_to_the_file_are_importable(tmp_path: Path) -> None:
    (tmp_path / "local_tools_for_test.py").write_text(
        "def ping(host: str) -> dict:\n    return {'ok': True}\n"
    )
    text = "tools: [local_tools_for_test:ping]\nscenarios: [{name: s, task: t, expected: ok}]\n"
    [s] = load_scenarios(write(tmp_path, text))
    assert s.tools[0].fn(host="x") == {"ok": True}


# -- schema inference -------------------------------------------------------------


def test_schema_types_and_required() -> None:
    def f(
        a: str,
        b: int,
        c: float = 1.0,
        d: bool = False,
        e: list[str] | None = None,
        *args: Any,
        **kw: Any,
    ) -> None: ...

    schema = schema_from_signature(f)
    assert schema["required"] == ["a", "b"]
    assert schema["properties"]["a"] == {"type": "string"}
    assert schema["properties"]["c"] == {"type": "number"}
    assert schema["properties"]["e"] == {}  # union: not mapped
    assert "additionalProperties" not in schema  # so the tool isn't sent as strict


def test_fully_typed_schema_is_strict_ready() -> None:
    def g(items: list[str], opts: dict[str, int]) -> None: ...

    schema = schema_from_signature(g)
    assert schema["properties"] == {"items": {"type": "array"}, "opts": {"type": "object"}}
    assert schema["additionalProperties"] is False
