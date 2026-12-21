"""Fault types, fault specs and fault profiles.

A ``FaultSpec`` says *what* to inject (one fault type and its options), *how
often* (``rate``) and *where* (``tools``). A ``FaultProfile`` is a named list of
specs: the unit a scenario is run under ("flaky-500s", "slow-search", ...).

Validation is strict on purpose: profiles usually come from YAML, and a typo
such as ``rat: 0.5`` must fail loudly instead of silently injecting nothing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class FaultType(StrEnum):
    LATENCY = "latency"
    """Adds a delay; if the delay exceeds the tool's deadline it becomes a timeout."""
    TIMEOUT = "timeout"
    """The call never returns within the deadline."""
    ERROR = "error"
    """An exception or an HTTP-style 500 / 429."""
    MALFORMED = "malformed"
    """Output that is not valid JSON (truncated, Python repr, HTML error page)."""
    WRONG_DATA = "wrong_data"
    """Valid-looking output with incorrect values, or an empty result."""


ERROR_MODES: tuple[str, ...] = ("exception", "http_500", "http_429")
MALFORMED_MODES: tuple[str, ...] = ("truncate", "python_repr", "html_error")
WRONG_DATA_MODES: tuple[str, ...] = ("perturb", "empty")

MODES: dict[FaultType, tuple[str, ...]] = {
    FaultType.LATENCY: (),
    FaultType.TIMEOUT: (),
    FaultType.ERROR: ERROR_MODES,
    FaultType.MALFORMED: MALFORMED_MODES,
    FaultType.WRONG_DATA: WRONG_DATA_MODES,
}

DEFAULT_DELAY_S: tuple[float, float] = (1.0, 3.0)

_SPEC_KEYS = frozenset({"type", "rate", "mode", "tools", "max_injections", "delay_s", "fields"})
_PROFILE_KEYS = frozenset({"name", "description", "faults"})


class ProfileError(ValueError):
    """A fault spec or fault profile is invalid."""


@dataclass(frozen=True)
class FaultSpec:
    """One fault type injected at ``rate`` (0.0-1.0) on each matching tool call.

    Attributes:
        type: Which fault to inject.
        rate: Probability that a given call gets this fault.
        mode: Sub-variant (see ``MODES``). ``None`` picks one at random per
            injection, using the same seeded RNG as the rate decision.
        tools: Restrict to these tool names. ``None`` means every tool.
        max_injections: Stop injecting after this many faults in one run.
            ``rate=1, max_injections=1`` models a transient failure that
            succeeds on retry.
        delay_s: ``(min, max)`` seconds for latency faults.
        fields: For ``wrong_data`` perturbation, only change leaves under these keys.
    """

    type: FaultType
    rate: float
    mode: str | None = None
    tools: frozenset[str] | None = None
    max_injections: int | None = None
    delay_s: tuple[float, float] = DEFAULT_DELAY_S
    fields: frozenset[str] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.type, FaultType):
            raise ProfileError(f"type must be a FaultType, got {self.type!r}")
        if isinstance(self.rate, bool) or not isinstance(self.rate, int | float):
            raise ProfileError(f"rate must be a number, got {self.rate!r}")
        if not 0.0 <= self.rate <= 1.0:
            raise ProfileError(f"rate must be between 0 and 1, got {self.rate}")
        allowed = MODES[self.type]
        if self.mode is not None and self.mode not in allowed:
            hint = f"one of {', '.join(allowed)}" if allowed else "no mode"
            raise ProfileError(f"{self.type} fault takes {hint}, got mode {self.mode!r}")
        lo, hi = self.delay_s
        if lo < 0 or hi < lo:
            raise ProfileError(f"delay_s must satisfy 0 <= min <= max, got {self.delay_s}")
        if self.max_injections is not None and self.max_injections < 0:
            raise ProfileError("max_injections must be >= 0")
        if self.fields is not None and self.type is not FaultType.WRONG_DATA:
            raise ProfileError("fields only applies to wrong_data faults")

    def applies_to(self, tool_name: str) -> bool:
        return self.tools is None or tool_name in self.tools

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> FaultSpec:
        if not isinstance(data, Mapping):
            raise ProfileError(f"a fault must be a mapping, got {type(data).__name__}")
        unknown = set(data) - _SPEC_KEYS
        if unknown:
            raise ProfileError(
                f"unknown fault key(s) {sorted(unknown)}; allowed: {sorted(_SPEC_KEYS)}"
            )
        for key in ("type", "rate"):
            if key not in data:
                raise ProfileError(f"fault is missing required key {key!r}")
        try:
            ftype = FaultType(data["type"])
        except ValueError:
            names = ", ".join(t.value for t in FaultType)
            raise ProfileError(f"unknown fault type {data['type']!r}; expected {names}") from None
        return cls(
            type=ftype,
            rate=data["rate"],
            mode=data.get("mode"),
            tools=_str_set(data.get("tools"), "tools"),
            max_injections=data.get("max_injections"),
            delay_s=_delay(data.get("delay_s", DEFAULT_DELAY_S)),
            fields=_str_set(data.get("fields"), "fields"),
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type.value, "rate": self.rate}
        if self.mode is not None:
            out["mode"] = self.mode
        if self.tools is not None:
            out["tools"] = sorted(self.tools)
        if self.max_injections is not None:
            out["max_injections"] = self.max_injections
        if self.type is FaultType.LATENCY:
            out["delay_s"] = list(self.delay_s)
        if self.fields is not None:
            out["fields"] = sorted(self.fields)
        return out


@dataclass(frozen=True)
class FaultProfile:
    """A named set of fault specs. At most one fault is injected per tool call:
    specs are checked in order and the first one whose roll hits wins."""

    name: str
    faults: tuple[FaultSpec, ...] = ()
    description: str = ""

    @property
    def fault_types(self) -> frozenset[FaultType]:
        return frozenset(spec.type for spec in self.faults)

    @classmethod
    def none(cls) -> FaultProfile:
        """The control profile: no faults. Used to measure baseline accuracy."""
        return cls(name="none", description="Control run: no faults injected.")

    @classmethod
    def single(cls, ftype: FaultType, rate: float = 1.0, **options: Any) -> FaultProfile:
        """A profile with one spec, named after its fault type and mode."""
        spec = FaultSpec(type=ftype, rate=rate, **options)
        name = ftype.value if spec.mode is None else f"{ftype.value}:{spec.mode}"
        return cls(name=name, faults=(spec,))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> FaultProfile:
        if not isinstance(data, Mapping):
            raise ProfileError(f"a profile must be a mapping, got {type(data).__name__}")
        unknown = set(data) - _PROFILE_KEYS
        if unknown:
            raise ProfileError(
                f"unknown profile key(s) {sorted(unknown)}; allowed: {sorted(_PROFILE_KEYS)}"
            )
        name = data.get("name")
        if not isinstance(name, str) or not name:
            raise ProfileError("profile needs a non-empty string 'name'")
        faults = data.get("faults", [])
        if not isinstance(faults, Sequence) or isinstance(faults, str):
            raise ProfileError(f"profile {name!r}: 'faults' must be a list")
        try:
            specs = tuple(FaultSpec.from_dict(f) for f in faults)
        except ProfileError as exc:
            raise ProfileError(f"profile {name!r}: {exc}") from None
        return cls(name=name, faults=specs, description=str(data.get("description", "")))

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "faults": [s.to_dict() for s in self.faults]}
        if self.description:
            out["description"] = self.description
        return out


def _str_set(value: Any, key: str) -> frozenset[str] | None:
    if value is None:
        return None
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise ProfileError(f"{key} must be a list of strings, got {value!r}")
    if not all(isinstance(v, str) for v in value):
        raise ProfileError(f"{key} must be a list of strings, got {value!r}")
    return frozenset(value)


def _delay(value: Any) -> tuple[float, float]:
    if isinstance(value, bool):
        raise ProfileError(f"delay_s must be a number or [min, max], got {value!r}")
    if isinstance(value, int | float):
        return (float(value), float(value))
    if isinstance(value, Sequence) and not isinstance(value, str) and len(value) == 2:
        try:
            return (float(value[0]), float(value[1]))
        except (TypeError, ValueError):
            pass
    raise ProfileError(f"delay_s must be a number or [min, max], got {value!r}")
