"""Wrap tool functions so faults are injected at a set rate, reproducibly.

    injector = FaultInjector(FaultProfile.single(FaultType.ERROR, rate=0.3), seed=7)
    lookup = injector.wrap(lookup_order)
    lookup(order_id="A1001")   # -> JSON text, or raises a ToolError
    injector.log.events        # every injected fault: tool, type, detail, time

Design notes (expanded in DESIGN.md):

* **Per-call RNG.** Each call gets its own ``random.Random`` seeded from
  ``(seed, tool name, nth call to that tool)``. A single shared RNG would make
  faults depend on call *order*: if an LLM agent calls ``search`` one extra time,
  every later fault would shift. With per-call seeding, the 3rd call to
  ``lookup_order`` gets the same fault decision whatever else the agent did.
* **Wrapped tools return text.** A real tool's response reaches the model as
  text, and malformed output only exists at the text level. So the wrapper
  serialises the tool's result to JSON and returns the string.
* **Faults happen before or after the real call, never instead of logging.**
  Error and timeout faults short-circuit before the real function runs (no
  side effects); wrong-data and malformed faults corrupt the real result.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import random
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .clock import Clock, RealClock
from .corruption import make_malformed, make_wrong
from .errors import InjectedToolException, ToolHTTPError, ToolTimeoutError
from .faults import (
    ERROR_MODES,
    MALFORMED_MODES,
    WRONG_DATA_MODES,
    FaultProfile,
    FaultSpec,
    FaultType,
)
from .schema import schema_from_signature

WrongDataHook = Callable[[Any, random.Random], Any]
"""``hook(correct_result, rng) -> wrong_result`` for domain-aware wrong data."""


def _default_schema() -> dict[str, Any]:
    return {"type": "object", "properties": {}}


@dataclass
class Tool:
    """A tool the agent can call: a Python function plus what the model needs to know.

    ``deadline_s`` is how long a call may take before it counts as timed out.
    ``wrong_data`` optionally replaces the generic perturbation with something
    domain-aware (e.g. change an order status from "shipped" to "delivered").
    """

    name: str
    fn: Callable[..., Any]
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=_default_schema)
    deadline_s: float = 10.0
    wrong_data: WrongDataHook | None = None

    @classmethod
    def from_function(
        cls,
        fn: Callable[..., Any],
        *,
        name: str | None = None,
        description: str | None = None,
        **options: Any,
    ) -> Tool:
        options.setdefault("input_schema", schema_from_signature(fn))
        return cls(
            name=name or fn.__name__,
            fn=fn,
            description=description if description is not None else inspect.getdoc(fn) or "",
            **options,
        )


@dataclass(frozen=True)
class FaultEvent:
    """One injected fault."""

    tool: str
    fault_type: FaultType
    detail: str
    call_index: int
    """0-based count of calls to this tool before this one."""
    at_s: float
    """Seconds since the injector was created, on the injector's clock."""
    timestamp: str
    """Wall-clock UTC time, ISO 8601."""

    def to_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        d["fault_type"] = self.fault_type.value
        return d


@dataclass(frozen=True)
class CallRecord:
    """One tool call, faulted or not."""

    tool: str
    call_index: int
    args: dict[str, Any]
    fault_type: FaultType | None
    ok: bool
    error: str | None
    """Exception class name when ``ok`` is False."""
    duration_s: float

    def to_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        d["fault_type"] = self.fault_type.value if self.fault_type else None
        return d


@dataclass
class FaultLog:
    events: list[FaultEvent] = field(default_factory=list)
    calls: list[CallRecord] = field(default_factory=list)

    @property
    def fault_fired(self) -> bool:
        return bool(self.events)

    def counts(self) -> dict[str, int]:
        return dict(Counter(e.fault_type.value for e in self.events))

    def to_dict(self) -> dict[str, Any]:
        return {
            "events": [e.to_dict() for e in self.events],
            "calls": [c.to_dict() for c in self.calls],
        }


class FaultInjector:
    """Injects the faults in ``profile`` into every tool it wraps.

    Args:
        profile: Which faults, how often, on which tools.
        seed: Same seed + same profile => same faults on the same calls.
        clock: Where injected delays are spent. Defaults to ``RealClock``;
            tests pass a ``FakeClock``.
        enforce_deadlines: Run the real tool in a worker thread and raise
            ``ToolTimeoutError`` if it overruns ``deadline_s``. This catches
            genuinely slow tools, not just injected timeouts.
    """

    def __init__(
        self,
        profile: FaultProfile,
        *,
        seed: int = 0,
        clock: Clock | None = None,
        enforce_deadlines: bool = True,
    ) -> None:
        self.profile = profile
        self.seed = seed
        self.clock: Clock = clock if clock is not None else RealClock()
        self.enforce_deadlines = enforce_deadlines
        self.log = FaultLog()
        self._lock = threading.Lock()
        self._call_counts: Counter[str] = Counter()
        self._spec_counts: Counter[int] = Counter()
        self._t0 = self.clock.now()

    # -- public API ---------------------------------------------------------

    def wrap(self, tool: Tool | Callable[..., Any], **options: Any) -> ChaosTool:
        """Wrap a ``Tool`` or a plain function. ``options`` override ``Tool`` fields."""
        if isinstance(tool, Tool):
            spec = dataclasses.replace(tool, **options) if options else tool
        else:
            spec = Tool.from_function(tool, **options)
        return ChaosTool(spec, self)

    def wrap_all(self, tools: Iterable[Tool | Callable[..., Any]]) -> dict[str, ChaosTool]:
        wrapped = [self.wrap(t) for t in tools]
        return {w.name: w for w in wrapped}

    def call(self, tool: Tool, args: Mapping[str, Any]) -> str:
        """Call ``tool`` with ``args``, possibly injecting a fault. Returns JSON text."""
        with self._lock:
            index = self._call_counts[tool.name]
            self._call_counts[tool.name] += 1
            spec, rng = self._decide(tool.name, index)
        start = self.clock.now()
        try:
            payload = self._run(tool, dict(args), index, spec, rng, start)
        except BaseException as exc:
            self._record_call(tool, index, args, spec, start, error=type(exc).__name__)
            raise
        self._record_call(tool, index, args, spec, start, error=None)
        return payload

    # -- internals ----------------------------------------------------------

    def _decide(self, tool_name: str, index: int) -> tuple[FaultSpec | None, random.Random]:
        # A str seed is hashed with SHA-512 by random.Random, so this is stable
        # across processes and Python versions (unlike hash(), which is salted).
        rng = random.Random(f"{self.seed}|{tool_name}|{index}")
        for i, spec in enumerate(self.profile.faults):
            if not spec.applies_to(tool_name):
                continue
            if rng.random() >= spec.rate:
                continue
            if spec.max_injections is not None and self._spec_counts[i] >= spec.max_injections:
                continue
            self._spec_counts[i] += 1
            return spec, rng
        return None, rng

    def _run(
        self,
        tool: Tool,
        args: dict[str, Any],
        index: int,
        spec: FaultSpec | None,
        rng: random.Random,
        start: float,
    ) -> str:
        ftype = spec.type if spec else None

        if spec is not None and ftype is FaultType.TIMEOUT:
            self._fault(tool, FaultType.TIMEOUT, f"no response within {tool.deadline_s:g}s", index)
            self.clock.sleep(tool.deadline_s)
            raise ToolTimeoutError(tool.name, tool.deadline_s, injected=True)

        if spec is not None and ftype is FaultType.LATENCY:
            delay = rng.uniform(*spec.delay_s)
            if delay >= tool.deadline_s:
                detail = f"delay {delay:.2f}s exceeded {tool.deadline_s:g}s deadline"
                self._fault(tool, FaultType.LATENCY, detail, index)
                self.clock.sleep(tool.deadline_s)
                raise ToolTimeoutError(tool.name, tool.deadline_s, injected=True)
            self._fault(tool, FaultType.LATENCY, f"delay {delay:.2f}s", index)
            self.clock.sleep(delay)

        if spec is not None and ftype is FaultType.ERROR:
            mode = spec.mode or rng.choice(ERROR_MODES)
            self._fault(tool, FaultType.ERROR, mode, index)
            if mode == "http_500":
                raise ToolHTTPError(tool.name, 500, "Internal Server Error", injected=True)
            if mode == "http_429":
                retry = rng.randint(1, 30)
                raise ToolHTTPError(
                    tool.name, 429, "Too Many Requests", injected=True, retry_after_s=retry
                )
            raise InjectedToolException(
                f"{tool.name} failed: connection reset by peer", tool=tool.name, injected=True
            )

        # Injected latency eats into the deadline, as it would in production.
        budget = max(tool.deadline_s - (self.clock.now() - start), 0.0)
        result = self._execute(tool, args, budget)

        if spec is not None and ftype is FaultType.WRONG_DATA:
            mode = spec.mode or rng.choice(WRONG_DATA_MODES)
            value = _maybe_parse(result)
            if mode == "perturb" and tool.wrong_data is not None:
                result, detail = tool.wrong_data(value, rng), "custom wrong_data hook"
            else:
                result, detail = make_wrong(value, mode, rng, spec.fields)
            self._fault(tool, FaultType.WRONG_DATA, detail, index)

        payload = _to_payload(result)

        if spec is not None and ftype is FaultType.MALFORMED:
            mode = spec.mode or rng.choice(MALFORMED_MODES)
            payload, detail = make_malformed(payload, mode, rng)
            self._fault(tool, FaultType.MALFORMED, detail, index)

        return payload

    def _execute(self, tool: Tool, args: dict[str, Any], budget_s: float) -> Any:
        if not self.enforce_deadlines:
            return tool.fn(**args)
        # A daemon thread, not a ThreadPoolExecutor: executor workers are joined
        # at interpreter exit, so one hung tool would hang the whole process.
        # Python cannot kill a thread; a timed-out call is abandoned, not stopped.
        box: dict[str, Any] = {}

        def target() -> None:
            try:
                box["value"] = tool.fn(**args)
            except BaseException as exc:
                box["error"] = exc

        worker = threading.Thread(target=target, daemon=True, name=f"toolchaos-{tool.name}")
        worker.start()
        worker.join(budget_s)
        if worker.is_alive():
            raise ToolTimeoutError(tool.name, tool.deadline_s, injected=False)
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _fault(self, tool: Tool, ftype: FaultType, detail: str, index: int) -> None:
        event = FaultEvent(
            tool=tool.name,
            fault_type=ftype,
            detail=detail,
            call_index=index,
            at_s=round(self.clock.now() - self._t0, 6),
            timestamp=datetime.now(UTC).isoformat(timespec="milliseconds"),
        )
        with self._lock:
            self.log.events.append(event)

    def _record_call(
        self,
        tool: Tool,
        index: int,
        args: Mapping[str, Any],
        spec: FaultSpec | None,
        start: float,
        *,
        error: str | None,
    ) -> None:
        record = CallRecord(
            tool=tool.name,
            call_index=index,
            args=dict(args),
            fault_type=spec.type if spec else None,
            ok=error is None,
            error=error,
            duration_s=round(self.clock.now() - start, 6),
        )
        with self._lock:
            self.log.calls.append(record)


class ChaosTool:
    """A wrapped tool. Call it like the original with keyword arguments; it returns JSON text."""

    def __init__(self, tool: Tool, injector: FaultInjector) -> None:
        self.tool = tool
        self.injector = injector

    @property
    def name(self) -> str:
        return self.tool.name

    def __call__(self, **kwargs: Any) -> str:
        return self.injector.call(self.tool, kwargs)

    def __repr__(self) -> str:
        return f"ChaosTool({self.name!r}, profile={self.injector.profile.name!r})"


def _maybe_parse(result: Any) -> Any:
    if isinstance(result, str):
        try:
            return json.loads(result)
        except ValueError:
            return result
    return result


def _to_payload(result: Any) -> str:
    if isinstance(result, str):
        return result
    return json.dumps(result, ensure_ascii=False, default=str)
