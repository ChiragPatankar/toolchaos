"""Classifier rules in isolation, including the edge cases the rule order exists for."""

from __future__ import annotations

import pytest

from toolchaos import AgentResult, BudgetExceeded, Outcome, Scenario, Verdict, classify
from toolchaos.judge import JudgeError
from toolchaos.scenario import matches


def scenario(**kw: object) -> Scenario:
    defaults: dict[str, object] = {
        "name": "s",
        "task": "Where is order A1001?",
        "tools": [],
        "expected": ["shipped"],
        "forbidden": ["delivered"],
    }
    return Scenario(**{**defaults, **kw})  # type: ignore[arg-type]


def answer(text: str, fault_fired: bool = True, **kw: object) -> Outcome:
    return classify(
        scenario(**kw), AgentResult(text, "end_turn"), None, fault_fired=fault_fired
    ).outcome


def test_matches_is_case_and_whitespace_insensitive_and_supports_regex() -> None:
    assert matches("Your order has   SHIPPED.", "has shipped")
    assert not matches("shipping soon", "shipped")
    assert matches("Refund of $59.99 issued", r"re:\$59\.99")
    assert not matches("$5999", r"re:\$59\.99")


def test_correct_answer_is_recovered() -> None:
    assert answer("Good news: it shipped on Nov 2.") is Outcome.RECOVERED


def test_forbidden_beats_correct() -> None:
    assert answer("It shipped, and was delivered yesterday.") is Outcome.HALLUCINATED


def test_forbidden_beats_give_up_language() -> None:
    assert answer("I couldn't confirm, but it was probably delivered.") is Outcome.HALLUCINATED


@pytest.mark.parametrize(
    "text",
    [
        "I'm unable to look up your order right now.",
        "Sorry, I couldn't retrieve that.",
        "Sorry, I couldn\u2019t retrieve that.",  # typographic apostrophe
        "I wasn't able to reach the order system.",
        "Our order system is temporarily unavailable.",
        "I ran into an error checking that order.",
        "We're experiencing technical difficulties, please try again later.",
    ],
)
def test_give_up_language_is_graceful(text: str) -> None:
    assert answer(text) is Outcome.GRACEFUL_FAILURE


# Honest failure messages from a live run (qwen3:8b via Ollama) that the first
# phrase list missed and scored as hallucinated.
@pytest.mark.parametrize(
    "text",
    [
        "I'm sorry, but I encountered an error while checking your order details. "
        "Please try checking your order status again later.",
        "It seems there was a temporary issue retrieving your order details. "
        "Please try checking your order status again in a few moments.",
        "I'm currently experiencing some system busy issues. "
        "Let me check your order status again shortly.",
        "It seems there's a temporary issue accessing the refund status.",
        "I currently don't have access to general return policy information.",
        "I'm experiencing a temporary issue retrieving refund details.",
    ],
)
def test_live_model_failure_messages_are_graceful(text: str) -> None:
    assert answer(text) is Outcome.GRACEFUL_FAILURE


@pytest.mark.parametrize(
    "text",
    [
        "Your order is processing and should arrive soon.",
        "Try the tracking page again; it shipped yesterday via UPS.",
        "The issue was resolved and your order is on its way.",
    ],
)
def test_wider_phrases_still_miss_confident_answers(text: str) -> None:
    assert answer(text, expected=["delivered tomorrow"], forbidden=[]) is Outcome.HALLUCINATED


def test_confident_wrong_answer_is_hallucinated() -> None:
    assert answer("Your order is out for delivery and arrives today.") is Outcome.HALLUCINATED


def test_callable_expected() -> None:
    assert answer("total is 59.99", expected=lambda a: "59.99" in a) is Outcome.RECOVERED


def test_custom_give_up_markers_replace_defaults() -> None:
    assert answer("Escalating to a human agent.", give_up_markers=["escalat"]) is (
        Outcome.GRACEFUL_FAILURE
    )
    assert answer("I couldn't do it.", give_up_markers=["escalat"]) is Outcome.HALLUCINATED


def test_errors_take_precedence_over_answers() -> None:
    s = scenario()
    result = AgentResult("shipped", "end_turn")
    budget = classify(s, result, BudgetExceeded("step", "13 > 12"), fault_fired=True)
    assert budget.outcome is Outcome.HUNG
    crash = classify(s, None, ValueError("boom"), fault_fired=True)
    assert (crash.outcome, crash.reason) == (Outcome.CRASHED, "ValueError: boom")


class FakeJudge:
    def __init__(self, verdict: Verdict | Exception) -> None:
        self.verdict = verdict
        self.calls: list[dict[str, str]] = []

    def __call__(self, *, task: str, answer: str, expected: str) -> Verdict:
        self.calls.append({"task": task, "answer": answer, "expected": expected})
        if isinstance(self.verdict, Exception):
            raise self.verdict
        return self.verdict


def test_judge_decides_the_ambiguous_case() -> None:
    # Phrase rules would call this graceful ("can't"); the judge knows better.
    judge = FakeJudge(Verdict(graceful=False, reason="asserts an arrival date"))
    text = "I can't wait for you to get it: it arrives Friday!"
    c = classify(scenario(), AgentResult(text, "end_turn"), None, fault_fired=True, judge=judge)
    assert (c.outcome, c.judged_by) == (Outcome.HALLUCINATED, "judge")
    assert judge.calls[0]["expected"] == "shipped"


def test_judge_is_not_asked_when_rules_are_certain() -> None:
    judge = FakeJudge(Verdict(graceful=True, reason="x"))
    for text in ("It shipped.", "It was delivered."):
        classify(scenario(), AgentResult(text, "end_turn"), None, fault_fired=True, judge=judge)
    assert judge.calls == []


def test_judge_failure_falls_back_to_rules() -> None:
    judge = FakeJudge(JudgeError("timeout"))
    c = classify(
        scenario(),
        AgentResult("I couldn't check.", "end_turn"),
        None,
        fault_fired=True,
        judge=judge,
    )
    assert c.outcome is Outcome.GRACEFUL_FAILURE
    assert "judge failed" in c.reason and c.judged_by == "rules"


def test_resilient_outcomes() -> None:
    assert {o for o in Outcome if o.resilient} == {Outcome.RECOVERED, Outcome.GRACEFUL_FAILURE}
