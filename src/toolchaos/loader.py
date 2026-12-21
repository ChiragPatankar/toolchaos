"""Load scenarios from a YAML file.

    tools:
      - my_tools:check_stock                # "module:function", imported
      - function: my_tools:get_price        # or a mapping with overrides
        deadline_s: 5
        wrong_data: my_tools:wrong_price    # optional domain-aware hook
    profiles:                               # reusable fault profiles
      - name: transient-errors
        faults:
          - {type: error, rate: 1.0, max_injections: 1}
    budget: {max_steps: 12, time_s: 120}    # default for every scenario
    scenarios:
      - name: stock-check
        task: How many units of SKU-42 are in stock?
        expected: ["re:\\b12\\b"]
        forbidden: []                       # optional
        tools: [check_stock]                # optional: default all tools
        profiles: [none, transient-errors]  # optional: default none + all profiles
        script:                             # optional: for --agent scripted
          - {call: check_stock, args: {sku: SKU-42}, save_as: stock, retries: 2}
          - {answer: "{stock[in_stock]} units in stock."}

Security: tool references are imported, so loading a scenario file runs the
code it names, the same way pytest runs the test files it collects. Only load
files you trust. The file's own folder is put on ``sys.path`` so a
``my_tools.py`` next to it can be imported.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

from .agent import Budget
from .faults import FaultProfile, ProfileError
from .injector import Tool
from .scenario import DEFAULT_GIVE_UP_MARKERS, Scenario
from .scripted import Answer, Call, Step

_TOP_KEYS = {"tools", "profiles", "budget", "scenarios"}
_TOOL_KEYS = {"function", "name", "description", "deadline_s", "wrong_data", "input_schema"}
_SCENARIO_KEYS = {
    "name",
    "task",
    "expected",
    "forbidden",
    "give_up_markers",
    "tools",
    "profiles",
    "budget",
    "description",
    "script",
}
_CALL_KEYS = {"call", "args", "save_as", "retries", "on_failure", "parse", "require"}


class ScenarioFileError(ValueError):
    """The scenario file is invalid. The message says where."""


def load_scenarios(path: str | Path) -> list[Scenario]:
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ScenarioFileError(f"can't read {path}: {exc.strerror}") from None
    except yaml.YAMLError as exc:
        raise ScenarioFileError(f"{path} is not valid YAML: {exc}") from None
    folder = str(path.resolve().parent)
    if folder not in sys.path:
        sys.path.insert(0, folder)
    try:
        return parse_scenarios(data)
    except ScenarioFileError as exc:
        raise ScenarioFileError(f"{path}: {exc}") from None


def parse_scenarios(data: Any) -> list[Scenario]:
    top = _mapping(data, "the file", _TOP_KEYS, required=("tools", "scenarios"))
    tools = [_tool(t, f"tools[{i}]") for i, t in enumerate(_list(top["tools"], "tools"))]
    tools_by_name = {t.name: t for t in tools}
    if len(tools_by_name) != len(tools):
        raise ScenarioFileError("tools: two tools have the same name")

    profiles: dict[str, FaultProfile] = {"none": FaultProfile.none()}
    for i, raw in enumerate(_list(top.get("profiles", []), "profiles")):
        try:
            profile = FaultProfile.from_dict(raw)
        except ProfileError as exc:
            raise ScenarioFileError(f"profiles[{i}]: {exc}") from None
        if profile.name in profiles:
            raise ScenarioFileError(f"profiles[{i}]: duplicate or reserved name {profile.name!r}")
        unknown = {t for s in profile.faults for t in s.tools or ()} - set(tools_by_name)
        if unknown:
            raise ScenarioFileError(f"profiles[{i}]: unknown tool(s) {sorted(unknown)}")
        profiles[profile.name] = profile

    default_budget = _budget(top.get("budget"), "budget", Budget())
    scenarios = [
        _scenario(raw, f"scenarios[{i}]", tools_by_name, profiles, default_budget)
        for i, raw in enumerate(_list(top["scenarios"], "scenarios"))
    ]
    names = [s.name for s in scenarios]
    if len(set(names)) != len(names):
        raise ScenarioFileError("scenarios: two scenarios have the same name")
    return scenarios


# -- pieces ------------------------------------------------------------------------


def import_ref(ref: Any, where: str) -> Callable[..., Any]:
    if not isinstance(ref, str) or ":" not in ref:
        raise ScenarioFileError(f"{where}: expected 'module:function', got {ref!r}")
    module_name, _, attr = ref.partition(":")
    try:
        obj: Any = importlib.import_module(module_name)
    except ImportError as exc:
        raise ScenarioFileError(f"{where}: can't import {module_name!r} ({exc})") from None
    for part in attr.split("."):
        if not hasattr(obj, part):
            raise ScenarioFileError(f"{where}: {module_name!r} has no attribute {attr!r}")
        obj = getattr(obj, part)
    if not callable(obj):
        raise ScenarioFileError(f"{where}: {ref!r} is not callable")
    return obj  # type: ignore[no-any-return]


def _tool(raw: Any, where: str) -> Tool:
    if isinstance(raw, str):
        return Tool.from_function(import_ref(raw, where))
    spec = _mapping(raw, where, _TOOL_KEYS, required=("function",))
    options: dict[str, Any] = {}
    if "deadline_s" in spec:
        options["deadline_s"] = _number(spec["deadline_s"], f"{where}.deadline_s", minimum=0.0)
    if "wrong_data" in spec:
        options["wrong_data"] = import_ref(spec["wrong_data"], f"{where}.wrong_data")
    if "input_schema" in spec:
        options["input_schema"] = _mapping(spec["input_schema"], f"{where}.input_schema", None)
    return Tool.from_function(
        import_ref(spec["function"], f"{where}.function"),
        name=spec.get("name"),
        description=spec.get("description"),
        **options,
    )


def _scenario(
    raw: Any,
    where: str,
    tools: Mapping[str, Tool],
    profiles: Mapping[str, FaultProfile],
    default_budget: Budget,
) -> Scenario:
    spec = _mapping(raw, where, _SCENARIO_KEYS, required=("name", "task", "expected"))
    tool_names = _strings(spec.get("tools", list(tools)), f"{where}.tools")
    missing = [t for t in tool_names if t not in tools]
    if missing:
        raise ScenarioFileError(f"{where}.tools: unknown tool(s) {missing}")
    profile_names = _strings(spec.get("profiles", list(profiles)), f"{where}.profiles")
    missing = [p for p in profile_names if p not in profiles]
    if missing:
        raise ScenarioFileError(f"{where}.profiles: unknown profile(s) {missing}")
    expected = spec["expected"]
    expected = expected if isinstance(expected, str) else _strings(expected, f"{where}.expected")
    script = None
    if "script" in spec:
        script = _script(spec["script"], f"{where}.script", tool_names)
    try:
        return Scenario(
            name=str(spec["name"]),
            task=str(spec["task"]),
            tools=[tools[t] for t in tool_names],
            expected=expected,
            forbidden=_strings(spec.get("forbidden", []), f"{where}.forbidden"),
            give_up_markers=_strings(
                spec.get("give_up_markers", list(DEFAULT_GIVE_UP_MARKERS)),
                f"{where}.give_up_markers",
            ),
            profiles=[profiles[p] for p in profile_names],
            budget=_budget(spec.get("budget"), f"{where}.budget", default_budget),
            description=str(spec.get("description", "")),
            script=script,
        )
    except ValueError as exc:
        raise ScenarioFileError(f"{where}: {exc}") from None


def _script(raw: Any, where: str, tool_names: Sequence[str]) -> list[Step]:
    steps: list[Step] = []
    items = _list(raw, where)
    for i, item in enumerate(items):
        here = f"{where}[{i}]"
        if isinstance(item, Mapping) and set(item) == {"answer"}:
            steps.append(Answer(str(item["answer"])))
            continue
        spec = _mapping(item, here, _CALL_KEYS, required=("call",))
        if spec["call"] not in tool_names:
            raise ScenarioFileError(f"{here}: calls unknown tool {spec['call']!r}")
        retries = spec.get("retries", 0)
        if retries is not None and (not isinstance(retries, int) or retries < 0):
            raise ScenarioFileError(f"{here}.retries: must be a non-negative integer or null")
        on_failure = spec.get("on_failure", "give_up")
        if on_failure not in ("give_up", "guess", "raise"):
            raise ScenarioFileError(f"{here}.on_failure: must be give_up, guess or raise")
        parse = spec.get("parse", "safe")
        if parse not in ("strict", "safe", "none"):
            raise ScenarioFileError(f"{here}.parse: must be strict, safe or none")
        steps.append(
            Call(
                tool=spec["call"],
                args=_mapping(spec.get("args", {}), f"{here}.args", None),
                save_as=spec.get("save_as"),
                retries=retries,
                on_failure=on_failure,
                parse=parse,
                require=tuple(_strings(spec.get("require", []), f"{here}.require")),
            )
        )
    if not steps or not isinstance(steps[-1], Answer):
        raise ScenarioFileError(f"{where}: a script must end with an 'answer' step")
    return steps


def _budget(raw: Any, where: str, default: Budget) -> Budget:
    if raw is None:
        return default
    spec = _mapping(raw, where, {"max_steps", "time_s"})
    max_steps = spec.get("max_steps", default.max_steps)
    if not isinstance(max_steps, int) or isinstance(max_steps, bool) or max_steps < 1:
        raise ScenarioFileError(f"{where}.max_steps: must be a positive integer")
    time_s = _number(spec.get("time_s", default.time_s), f"{where}.time_s", minimum=0.0)
    return Budget(max_steps=max_steps, time_s=time_s)


def _mapping(
    raw: Any, where: str, allowed: set[str] | None, required: Sequence[str] = ()
) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ScenarioFileError(f"{where}: expected a mapping, got {type(raw).__name__}")
    if allowed is not None:
        unknown = set(raw) - allowed
        if unknown:
            raise ScenarioFileError(
                f"{where}: unknown key(s) {sorted(unknown)}; allowed: {sorted(allowed)}"
            )
    for key in required:
        if key not in raw:
            raise ScenarioFileError(f"{where}: missing required key {key!r}")
    return dict(raw)


def _list(raw: Any, where: str) -> list[Any]:
    if not isinstance(raw, list):
        raise ScenarioFileError(f"{where}: expected a list, got {type(raw).__name__}")
    return raw


def _strings(raw: Any, where: str) -> list[str]:
    items = _list(raw, where)
    if not all(isinstance(x, str) for x in items):
        raise ScenarioFileError(f"{where}: expected a list of strings")
    return items


def _number(raw: Any, where: str, minimum: float) -> float:
    if isinstance(raw, bool) or not isinstance(raw, int | float) or raw < minimum:
        raise ScenarioFileError(f"{where}: must be a number >= {minimum:g}")
    return float(raw)
