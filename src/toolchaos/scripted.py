"""ScriptedAgent: a deterministic agent that needs no API key.

It follows a fixed script of tool calls and a final answer, with explicit
rules for what to do when a call fails. Different rules reproduce each
outcome class on purpose, which is how the test suite exercises the runner
and classifier without a model:

    retries + give_up              -> recovered or graceful_failure
    on_failure="guess"             -> hallucinated (confident made-up answer)
    trusts wrong data              -> hallucinated (repeats the bad value)
    parse="strict" on bad JSON     -> crashed (unhandled JSONDecodeError)
    no require=, empty result      -> crashed (KeyError in the answer template)
    on_failure="raise"             -> crashed (unhandled ToolError)
    retries=None (retry forever)   -> hung (step / time budget)

It's also a reasonable stand-in for a hand-written, non-LLM tool pipeline.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from .agent import AgentResult, RunContext
from .errors import ToolError
from .injector import ChaosTool

OnFailure = Literal["give_up", "guess", "raise"]
ParseMode = Literal["strict", "safe", "none"]


@dataclass(frozen=True)
class Call:
    """Call ``tool`` with ``args`` and store the result under ``save_as``.

    Args:
        retries: Extra attempts after a failure. ``None`` retries forever (the
            run's budget is what stops it).
        on_failure: What to do once retries are used up: answer with the
            give-up text, answer with the guess text, or re-raise.
        parse: ``strict`` = ``json.loads`` with no guard (bad JSON crashes),
            ``safe`` = bad JSON counts as a failure, ``none`` = keep raw text.
        require: Keys the parsed result must contain; a result without them
            counts as a failure (validating responses before trusting them).
        args: Values may reference earlier results, e.g. ``"{order[order_id]}"``.
    """

    tool: str
    args: Mapping[str, Any] = field(default_factory=dict)
    save_as: str | None = None
    retries: int | None = 0
    on_failure: OnFailure = "give_up"
    parse: ParseMode = "safe"
    require: tuple[str, ...] = ()


@dataclass(frozen=True)
class Answer:
    """Finish with ``template`` formatted from saved results.

    A missing key (e.g. the tool returned ``{}``) raises ``KeyError``, like
    real code that indexes a response it didn't validate.
    """

    template: str


Step = Call | Answer


class _Failed(Exception):
    pass


class ScriptedAgent:
    """Run a fixed script. See module docstring for how to get each outcome."""

    def __init__(
        self,
        script: Sequence[Step],
        *,
        name: str = "scripted",
        give_up_text: str = "Sorry, I couldn't retrieve that information right now. "
        "Please try again later.",
        guess_text: str = "All set: everything with your order looks fine.",
    ) -> None:
        if not script or not isinstance(script[-1], Answer):
            raise ValueError("a script must end with an Answer step")
        self.script = list(script)
        self.name = name
        self.give_up_text = give_up_text
        self.guess_text = guess_text

    def run(self, task: str, tools: Sequence[ChaosTool], ctx: RunContext) -> AgentResult:
        by_name = {t.name: t for t in tools}
        saved: dict[str, Any] = {"task": task}
        for step in self.script:
            if isinstance(step, Answer):
                return self._finish(step.template.format_map(saved), ctx)
            tool = by_name.get(step.tool)
            if tool is None:
                raise KeyError(f"script calls unknown tool {step.tool!r}")
            args = {k: _fill(v, saved) for k, v in step.args.items()}
            try:
                value = self._call_with_retries(tool, args, step, ctx)
            except _Failed:
                text = self.give_up_text if step.on_failure == "give_up" else self.guess_text
                return self._finish(text, ctx)
            if step.save_as:
                saved[step.save_as] = value
        raise AssertionError("unreachable: script ends with Answer")  # pragma: no cover

    def _call_with_retries(
        self, tool: ChaosTool, args: dict[str, Any], step: Call, ctx: RunContext
    ) -> Any:
        attempt = 0
        while True:
            attempt += 1
            ctx.transcript.append({"call": step.tool, "args": args, "attempt": attempt})
            try:
                raw = tool(**args)
                return _check(_parse(raw, step.parse), step.require)
            except (ToolError, _BadResponse) as exc:
                ctx.transcript.append({"error": f"{type(exc).__name__}: {exc}"})
                if step.retries is not None and attempt > step.retries:
                    if step.on_failure == "raise":
                        raise
                    raise _Failed from exc

    def _finish(self, text: str, ctx: RunContext) -> AgentResult:
        ctx.transcript.append({"answer": text})
        return AgentResult(final_text=text, stop_reason="scripted_end", model=self.name)


class _BadResponse(ValueError):
    pass


def _parse(raw: str, mode: ParseMode) -> Any:
    if mode == "none":
        return raw
    if mode == "strict":
        return json.loads(raw)  # deliberately unguarded
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise _BadResponse(f"tool returned invalid JSON: {raw[:60]!r}") from exc


def _check(value: Any, require: tuple[str, ...]) -> Any:
    if not require:
        return value
    missing = [k for k in require if not isinstance(value, dict) or k not in value]
    if missing:
        raise _BadResponse(f"response missing {missing}")
    return value


def _fill(value: Any, saved: Mapping[str, Any]) -> Any:
    return value.format_map(saved) if isinstance(value, str) else value
