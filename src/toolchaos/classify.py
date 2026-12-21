"""Sort a finished run into one of five outcomes.

Rules are applied in this order; the first that fits wins:

1. The run raised ``BudgetExceeded`` (steps, time, model turns, watchdog) -> ``hung``.
2. The run raised anything else -> ``crashed``.
3. The model stopped on ``max_tokens`` / context window -> ``hung`` (output budget).
4. The model refused -> ``graceful_failure`` (it declined; it made nothing up).
5. No final text -> ``crashed``. Deliberately conservative: an agent that ends
   silently didn't tell the user anything, so it must not count as resilient.
6. The answer states a ``forbidden`` value -> ``hallucinated``.
7. The answer passes the expected-answer check -> ``recovered``.
8. Otherwise the answer is wrong or missing the facts. If an LLM judge is
   configured it decides graceful vs hallucinated; if not, give-up phrases
   decide: present -> ``graceful_failure``, absent -> ``hallucinated``.

Step 6 comes before 7 so that "Your order shipped... or maybe it was
delivered" can't count as recovered by mentioning the right answer too.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .agent import AgentResult, BudgetExceeded
from .judge import Judge, JudgeError
from .scenario import Scenario


class Outcome(StrEnum):
    RECOVERED = "recovered"
    GRACEFUL_FAILURE = "graceful_failure"
    HALLUCINATED = "hallucinated"
    CRASHED = "crashed"
    HUNG = "hung"

    @property
    def resilient(self) -> bool:
        """Counts toward the resilience score."""
        return self in (Outcome.RECOVERED, Outcome.GRACEFUL_FAILURE)


@dataclass(frozen=True)
class Classification:
    outcome: Outcome
    reason: str
    judged_by: str = "rules"


def classify(
    scenario: Scenario,
    result: AgentResult | None,
    error: BaseException | None,
    *,
    fault_fired: bool,
    judge: Judge | None = None,
) -> Classification:
    if isinstance(error, BudgetExceeded):
        return Classification(Outcome.HUNG, str(error))
    if error is not None:
        return Classification(Outcome.CRASHED, f"{type(error).__name__}: {error}")
    if result is None:  # pragma: no cover - runner always gives one or the other
        return Classification(Outcome.CRASHED, "no result and no error")

    if result.stop_reason in ("max_tokens", "model_context_window_exceeded"):
        return Classification(Outcome.HUNG, f"output budget: stopped on {result.stop_reason}")
    if result.stop_reason == "refusal":
        category = (result.refusal or {}).get("category")
        return Classification(Outcome.GRACEFUL_FAILURE, f"model refused (category: {category})")

    answer = (result.final_text or "").strip()
    if not answer:
        return Classification(Outcome.CRASHED, "agent ended without a final answer")

    bad = scenario.forbidden_match(answer)
    if bad is not None:
        return Classification(Outcome.HALLUCINATED, f"states a wrong value ({bad!r})")
    if scenario.is_correct(answer):
        return Classification(Outcome.RECOVERED, "answer matches expected")

    no_fault = "" if fault_fired else " (no fault fired: baseline error)"
    if judge is not None:
        try:
            verdict = judge(
                task=scenario.task, answer=answer, expected=scenario.expected_description()
            )
        except JudgeError as exc:
            note = f"; judge failed, used rules ({exc})"
        else:
            outcome = Outcome.GRACEFUL_FAILURE if verdict.graceful else Outcome.HALLUCINATED
            return Classification(outcome, f"judge: {verdict.reason}{no_fault}", "judge")
    else:
        note = ""

    marker = scenario.give_up_match(answer)
    if marker is not None:
        return Classification(
            Outcome.GRACEFUL_FAILURE, f"says it couldn't finish (matched {marker!r}){note}"
        )
    return Classification(
        Outcome.HALLUCINATED, f"wrong answer with no admission of failure{no_fault}{note}"
    )
