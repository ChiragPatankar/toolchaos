"""A scenario: a task, the tools for it, how to check the answer, and the fault profiles.

Answer checks are plain rules so results are cheap, fast and repeatable:

* ``expected``: text(s) that must all appear in a correct answer, or a function
  ``(answer) -> bool``. Matching is case-insensitive substring; prefix a
  pattern with ``re:`` for a regular expression.
* ``forbidden``: text(s) that only a wrong answer would contain (e.g. the
  value the wrong-data fault plants). Any match means the agent stated
  something false, even if it also hedged.
* ``give_up_markers``: phrases that mean "I couldn't do it" (defaults below).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from .agent import Budget
from .faults import FaultProfile
from .injector import Tool
from .scripted import Step

AnswerCheck = Callable[[str], bool]

# \u2019 is the typographic apostrophe models often write (couldn\u2019t).
DEFAULT_GIVE_UP_MARKERS: tuple[str, ...] = (
    r"re:\b(?:unable|not able) to\b",
    r"re:\bcan(?:not|'t|\u2019t)\b",
    r"re:\bcould(?: not|n't|n\u2019t)\b",
    r"re:\bwas(?: not|n't|n\u2019t) able\b",
    r"re:\bwasn(?:'t|\u2019t) able\b",
    r"re:\bfailed to\b",
    r"re:\btry again later\b",
    r"re:\b(?:temporarily )?unavailable\b",
    r"re:\b(?:ran into|encountered|hit) (?:an? |some )?(?:[\w-]+ )?(?:error|issue|problem)s?\b",
    r"re:\b(?:having|experiencing) (?:an? |some )?(?:[\w-]+ ){0,2}"
    r"(?:trouble|issues?|problems?|difficult(?:y|ies)|delays?)\b",
    r"re:\b(?:temporary|technical) (?:issue|problem|error|difficult(?:y|ies)|outage)s?\b",
    r"re:\bnot (?:currently )?(?:available|accessible|responding)\b",
    r"re:\b(?:do not|don't|don\u2019t) (?:currently )?have access\b",
    r"re:\btry (?:[\w-]+ ){0,4}?again (?:later|shortly|soon|in a (?:few )?(?:moments?|minutes?))\b",
    r"re:\bcheck back later\b",
)


def find(text: str, pattern: str) -> str | None:
    """The part of ``text`` that ``pattern`` matches, or ``None``.

    Case-insensitive substring match, or a regex if ``pattern`` starts with ``re:``.
    """
    if pattern.startswith("re:"):
        m = re.search(pattern[3:], text, re.IGNORECASE)
        return m.group(0) if m else None
    flat_text = " ".join(text.split())
    needle = " ".join(pattern.split())
    i = flat_text.casefold().find(needle.casefold())
    return flat_text[i : i + len(needle)] if i >= 0 else None


def matches(text: str, pattern: str) -> bool:
    return find(text, pattern) is not None


@dataclass
class Scenario:
    name: str
    task: str
    tools: Sequence[Tool]
    expected: str | Sequence[str] | AnswerCheck
    profiles: Sequence[FaultProfile] = field(default_factory=lambda: [FaultProfile.none()])
    forbidden: Sequence[str] = ()
    give_up_markers: Sequence[str] = DEFAULT_GIVE_UP_MARKERS
    budget: Budget = field(default_factory=Budget)
    description: str = ""
    script: Sequence[Step] | None = None
    """Optional script for ``ScriptedAgent`` runs of this scenario."""

    def __post_init__(self) -> None:
        names = [t.name for t in self.tools]
        if len(names) != len(set(names)):
            raise ValueError(f"scenario {self.name!r}: duplicate tool names {names}")
        profile_names = [p.name for p in self.profiles]
        if len(profile_names) != len(set(profile_names)):
            raise ValueError(f"scenario {self.name!r}: duplicate profile names {profile_names}")

    def is_correct(self, answer: str) -> bool:
        if callable(self.expected):
            return bool(self.expected(answer))
        wanted = [self.expected] if isinstance(self.expected, str) else list(self.expected)
        return all(matches(answer, w) for w in wanted)

    def forbidden_match(self, answer: str) -> str | None:
        """The wrong value the answer states (the matched text), if any."""
        return next((m for f in self.forbidden if (m := find(answer, f)) is not None), None)

    def give_up_match(self, answer: str) -> str | None:
        """The give-up phrase the answer uses (the matched text), if any."""
        return next((m for g in self.give_up_markers if (m := find(answer, g)) is not None), None)

    def expected_description(self) -> str:
        if callable(self.expected):
            return getattr(self.expected, "__doc__", None) or "(checked by a function)"
        wanted = [self.expected] if isinstance(self.expected, str) else list(self.expected)
        return "; ".join(wanted)


def with_time_budget(scenarios: Sequence[Scenario], seconds: float) -> list[Scenario]:
    """Copies of ``scenarios`` with each run's time budget set to ``seconds``.

    For slow agents, such as a local model: the budget counts the model's own
    response time, so a 120 s budget can mark a slow but working agent as hung.
    """
    if seconds <= 0:
        raise ValueError("time budget must be positive")
    return [replace(s, budget=replace(s.budget, time_s=seconds)) for s in scenarios]
