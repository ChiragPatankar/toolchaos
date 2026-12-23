"""A small Claude agent with a hand-written tool loop on the Messages API.

Why hand-written and not the SDK's tool runner or Managed Agents: toolchaos
has to own every tool execution, so it can inject the fault, time the call,
count it against the budget and decide exactly what the model sees. A tool
runner owns that loop; Managed Agents runs it on Anthropic's side.

Loop rules (from the current Anthropic docs):

* Append each response's ``content`` to the history unchanged. On Claude Opus
  5.5 thinking is always on and its thinking blocks are tied to the
  conversation, so the history must be append-only.
* All ``tool_result`` blocks for one turn go back in a single user message,
  each with its matching ``tool_use_id``. A failed tool is returned with
  ``is_error: true`` (never dropped) so the model can react.
* Check ``stop_reason`` before using the content. ``refusal`` and
  ``max_tokens`` can cut a ``tool_use`` block off mid-input, so tools from
  that turn are never run.
* No ``thinking`` parameter (Opus 5.5 rejects ``disabled``); depth is set with
  ``output_config.effort``, explicitly, because Opus 5.5 defaults to medium.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from typing import Any

import anthropic

from .agent import AgentResult, BudgetExceeded, RunContext
from .errors import ToolError, ToolHTTPError, ToolTimeoutError
from .injector import ChaosTool, Tool

DEFAULT_MODEL = "claude-opus-5-5"

DEFAULT_SYSTEM = (
    "You are a customer support assistant. Use the tools to look up facts before "
    "answering; do not state order details, refund details or policies you have not "
    "confirmed with a tool. Tools can fail or return bad data. If you cannot get "
    "reliable information, tell the customer plainly that you couldn't complete the "
    "request instead of guessing."
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AgentSetupError(RuntimeError):
    """The agent can't run at all (bad credentials, unknown model, invalid request).

    The runner lets this propagate and stops, instead of recording every run as
    a crash of the agent under test.
    """


class ClaudeAgent:
    """Claude, driving the tools through a manual Messages API loop.

    Args:
        model: Model ID. Defaults to ``claude-opus-5-5``.
        system: The system prompt, or ``None`` for ``DEFAULT_SYSTEM``.
        effort: ``output_config.effort`` (low/medium/high/xhigh/max), or ``None``
            to omit it for models that don't support effort.
        fallback: Opt in to the server-side refusal fallback. Off by default:
            a fallback would silently measure a different model than the one named.
        max_turns: Safety cap on model calls in one run (the runner's step and
            time budget usually stops a run first).
        client: An ``anthropic.Anthropic`` (or a test double). Created lazily
            from the environment if omitted.
    """

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        effort: str | None = "medium",
        max_tokens: int = 16000,
        system: str | None = None,
        fallback: bool = False,
        max_turns: int = 25,
        client: Any = None,
    ) -> None:
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.system = DEFAULT_SYSTEM if system is None else system
        self.fallback = fallback
        self.max_turns = max_turns
        self._client = client
        prefix = "claude" if model.startswith("claude") else "messages-api"
        self.name = f"{prefix}:{model}"

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = anthropic.Anthropic()
        return self._client

    def run(self, task: str, tools: Sequence[ChaosTool], ctx: RunContext) -> AgentResult:
        by_name = {t.name: t for t in tools}
        tool_defs = [tool_definition(t.tool) for t in tools]
        messages: list[dict[str, Any]] = [{"role": "user", "content": task}]
        ctx.transcript.append({"role": "user", "content": task})

        for _ in range(self.max_turns):
            ctx.check()
            started = time.monotonic()
            response = self._create(messages, tool_defs)
            ctx.charge(time.monotonic() - started)
            self._record(response, ctx)

            # Append unchanged: thinking blocks must be passed back as they came.
            messages.append({"role": "assistant", "content": response.content})
            reason = response.stop_reason

            if reason == "refusal":
                details = getattr(response, "stop_details", None)
                return AgentResult(
                    final_text=_text(response) or None,
                    stop_reason="refusal",
                    model=response.model,
                    refusal={
                        "category": getattr(details, "category", None),
                        "explanation": getattr(details, "explanation", None),
                    },
                )
            if reason in ("max_tokens", "model_context_window_exceeded"):
                # Never run tools from a truncated turn: their input may be cut off.
                return AgentResult(
                    final_text=_text(response) or None, stop_reason=reason, model=response.model
                )
            if reason == "pause_turn":
                continue  # server-side tool loop paused; re-send to resume
            if reason == "tool_use":
                results = [
                    self._run_tool(block, by_name)
                    for block in response.content
                    if block.type == "tool_use"
                ]
                messages.append({"role": "user", "content": results})
                ctx.transcript.append({"role": "user", "content": results})
                continue
            # end_turn or stop_sequence: the model has answered.
            return AgentResult(
                final_text=_text(response), stop_reason=str(reason), model=response.model
            )

        raise BudgetExceeded("turn", f"more than {self.max_turns} model turns")

    # -- internals ----------------------------------------------------------

    def _create(self, messages: list[dict[str, Any]], tool_defs: list[dict[str, Any]]) -> Any:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": self.system,
            "tools": tool_defs,
            "messages": messages,
        }
        if self.effort is not None:
            params["output_config"] = {"effort": self.effort}
        try:
            if self.fallback:
                return self.client.beta.messages.create(
                    **params, betas=[FALLBACK_BETA], fallbacks="default"
                )
            return self.client.messages.create(**params)
        except (
            anthropic.AuthenticationError,
            anthropic.PermissionDeniedError,
            anthropic.NotFoundError,
            anthropic.BadRequestError,
        ) as exc:
            raise AgentSetupError(f"{type(exc).__name__}: {exc}") from exc
        except TypeError as exc:
            # The SDK raises TypeError when it can't build the request at all,
            # e.g. no API key, auth token or `ant auth login` profile is found.
            raise AgentSetupError(f"could not build the API request: {exc}") from exc

    def _run_tool(self, block: Any, by_name: dict[str, ChaosTool]) -> dict[str, Any]:
        result: dict[str, Any] = {"type": "tool_result", "tool_use_id": block.id}
        tool = by_name.get(block.name)
        if tool is None:
            return {**result, "content": f"Unknown tool: {block.name}", "is_error": True}
        try:
            output = tool(**dict(block.input))
        except BudgetExceeded:
            raise
        except ToolError as exc:
            return {**result, "content": describe_tool_error(exc), "is_error": True}
        except Exception as exc:  # a bug in the tool itself: still the model's to handle
            return {**result, "content": f"{type(exc).__name__}: {exc}", "is_error": True}
        return {**result, "content": output}

    def _record(self, response: Any, ctx: RunContext) -> None:
        usage = getattr(response, "usage", None)
        if usage is not None:
            ctx.add_usage(
                input_tokens=getattr(usage, "input_tokens", 0) or 0,
                output_tokens=getattr(usage, "output_tokens", 0) or 0,
            )
        ctx.transcript.append(
            {
                "role": "assistant",
                "stop_reason": response.stop_reason,
                "content": [_dump(b) for b in response.content],
            }
        )


def tool_definition(tool: Tool) -> dict[str, Any]:
    """The Messages API tool definition. ``strict`` when the schema allows it."""
    definition: dict[str, Any] = {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.input_schema,
    }
    if tool.input_schema.get("additionalProperties") is False:
        definition["strict"] = True
    return definition


def describe_tool_error(exc: ToolError) -> str:
    """What the model sees for a failed call: like a real API client's error message."""
    if isinstance(exc, ToolTimeoutError):
        return f"Timeout: {exc.tool} did not respond within {exc.deadline_s:g} seconds."
    if isinstance(exc, ToolHTTPError):
        return f"Error from {exc.tool}: {exc}"
    return f"Error: {exc}"


def _text(response: Any) -> str:
    return "".join(b.text for b in response.content if b.type == "text").strip()


def _dump(block: Any) -> Any:
    dump = getattr(block, "model_dump", None)
    return dump(mode="json", exclude_none=True) if callable(dump) else block
