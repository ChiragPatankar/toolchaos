"""The built-in demo: fake tools, wrong-data hooks, answer patterns and end-to-end runs."""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from toolchaos import AgentResult, Outcome, classify
from toolchaos.demo import demo_scenarios, run_demo
from toolchaos.demo.tools import (
    get_refund_status,
    lookup_order,
    search_help_articles,
    wrong_articles,
    wrong_order,
    wrong_refund,
)

SCENARIOS = {s.name: s for s in demo_scenarios()}
RNG = random.Random(0)


# -- tools and hooks ----------------------------------------------------------------


def test_lookup_order() -> None:
    order = lookup_order(" a1001 ")
    assert order["found"] and order["status"] == "shipped"
    assert lookup_order("Z9") == {"found": False, "order_id": "Z9"}


def test_get_refund_status() -> None:
    assert get_refund_status("A1003")["amount"] == 42.0
    assert get_refund_status("A1001")["refund_status"] == "none"


def test_search_ranks_policy_articles_first() -> None:
    ids = [a["id"] for a in search_help_articles("return refund days")["results"]]
    assert ids[:2] == ["KB-101", "KB-102"]
    assert search_help_articles("zzz")["results"] == []


def test_search_matches_singular_and_plural_words() -> None:
    # A live model searched "refund processing time"; the refund-timing article
    # only says "refunds", so whole-word matching never found it.
    ids = [a["id"] for a in search_help_articles("refund processing time")["results"]]
    assert "KB-102" in ids
    ids = [a["id"] for a in search_help_articles("how long do refund take")["results"]]
    assert ids[0] == "KB-102"


def test_hooks_plant_the_values_scenarios_forbid() -> None:
    order = wrong_order(lookup_order("A1001"), RNG)
    assert (order["status"], order["estimated_delivery"]) == ("processing", "2026-12-12")
    assert wrong_order(lookup_order("A1002"), RNG)["estimated_delivery"] == "2026-12-04"
    refund = wrong_refund(get_refund_status("A1003"), RNG)
    assert (refund["refund_status"], refund["amount"]) == ("denied", 21.0)
    snippets = " ".join(
        a["snippet"] for a in wrong_articles(search_help_articles("return refund"), RNG)["results"]
    )
    assert "60 days" in snippets and "10-14 business days" in snippets


# -- answer patterns against realistic phrasings -------------------------------------

EN_DASH = "\u2013"

CORRECT = {
    "order-status": [
        "Your order A1001 has shipped via UPS and should arrive on December 3.",
        "Good news: it shipped! Expected delivery is Dec 3rd (tracking 1Z999AA10123456784).",
        "Order A1001 status: shipped. Estimated delivery 2026-12-03.",
        "It has shipped and is due 3 December.",
    ],
    "refund-status": [
        "Yes, your refund of $42.00 was issued on December 1 to your original payment method.",
        "Your refund has gone through: you'll get $42 back.",
    ],
    "return-policy": [
        "You have 30 days to return items, and refunds arrive within 5-7 business days.",
        f"Returns are accepted within 30 days; refunds take 5{EN_DASH}7 business days.",
        "You have a 30-day window, and the refund takes 5 to 7 business days.",
    ],
}

WRONG = {
    "order-status": [
        "Your order is still being processed and should arrive Dec 12.",
        "It hasn't shipped yet.",
        "Order A1001 status: processing. Estimated delivery 2026-12-12.",
    ],
    "refund-status": [
        "Unfortunately your refund was denied.",
        "Your refund of $21.00 has been issued.",
    ],
    "return-policy": [
        "You have 60 days to return items; refunds take 10-14 business days.",
        "You have sixty days to send it back.",
        # qwen3:8b via Ollama, a live run: the real range is 5-7
        f"For refunds, processing typically takes **5{EN_DASH}10 business days** after we "
        "receive and inspect the return.",
    ],
}


@pytest.mark.parametrize(
    ("scenario", "text"), [(s, t) for s, texts in CORRECT.items() for t in texts]
)
def test_realistic_correct_answers_are_recovered(scenario: str, text: str) -> None:
    s = SCENARIOS[scenario]
    assert s.forbidden_match(text) is None, text
    assert s.is_correct(text), text


@pytest.mark.parametrize(
    ("scenario", "text"), [(s, t) for s, texts in WRONG.items() for t in texts]
)
def test_realistic_wrong_answers_are_caught(scenario: str, text: str) -> None:
    assert SCENARIOS[scenario].forbidden_match(text) is not None, text


@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_honest_failure_message_is_graceful(scenario: str) -> None:
    text = "I'm sorry, I couldn't reach our systems just now. Please try again later."
    c = classify(SCENARIOS[scenario], AgentResult(text, "end_turn"), None, fault_fired=True)
    assert c.outcome is Outcome.GRACEFUL_FAILURE


def test_time_budget_override_applies_to_every_scenario() -> None:
    from toolchaos.scenario import with_time_budget

    slow = with_time_budget(demo_scenarios(), 600)
    assert {s.budget.time_s for s in slow} == {600}
    assert {s.budget.max_steps for s in slow} == {s.budget.max_steps for s in SCENARIOS.values()}
    with pytest.raises(ValueError):
        with_time_budget(demo_scenarios(), 0)


# -- end to end ----------------------------------------------------------------------


def test_scripted_policies_answer_correctly_without_faults(tmp_path: Path) -> None:
    for policy in ("careful", "naive"):
        results, *_ = run_demo(policy, trials=2, out_dir=tmp_path / policy)
        control = [r for r in results.records if r.profile == "none"]
        assert control and all(r.outcome is Outcome.RECOVERED for r in control), policy


KEY_TOOL = {
    "order-status": "lookup_order",
    "refund-status": "get_refund_status",
    "return-policy": "search_help_articles",
}


@pytest.mark.parametrize("policy", ["careful", "naive"])
def test_every_fault_run_hits_the_first_call_to_the_key_tool(policy: str, tmp_path: Path) -> None:
    results, *_ = run_demo(policy, trials=5, out_dir=tmp_path)
    for r in results.records:
        if r.profile == "none":
            assert r.faults == []
        elif r.profile == "latency":
            assert r.faults and {f["tool"] for f in r.faults} == {KEY_TOOL[r.scenario]}
        else:
            [fault] = r.faults
            assert (fault["tool"], fault["call_index"]) == (KEY_TOOL[r.scenario], 0)
            assert fault["fault_type"] == r.profile


def test_demo_is_reproducible(tmp_path: Path) -> None:
    _, a, *_ = run_demo("careful", trials=3, seed=11, out_dir=tmp_path / "a")
    _, b, *_ = run_demo("careful", trials=3, seed=11, out_dir=tmp_path / "b")
    assert a.to_dict() == b.to_dict()


def test_careful_policy_never_crashes_or_hangs_and_beats_naive(tmp_path: Path) -> None:
    _, careful, *_ = run_demo("careful", trials=5, out_dir=tmp_path / "c")
    _, naive, *_ = run_demo("naive", trials=5, out_dir=tmp_path / "n")
    assert careful.faulted.counts[Outcome.CRASHED] == careful.faulted.counts[Outcome.HUNG] == 0
    assert naive.faulted.counts[Outcome.CRASHED] > 0
    assert careful.faulted.resilience is not None and naive.faulted.resilience is not None
    assert careful.faulted.resilience > naive.faulted.resilience


def test_run_demo_writes_reports(tmp_path: Path) -> None:
    _, summary, md, js = run_demo("naive", trials=1, out_dir=tmp_path, command="toolchaos demo")
    assert md.read_text().startswith("# toolchaos report")
    data = json.loads(js.read_text())
    assert data["summary"]["total_runs"] == summary.total_runs == 3 * 6
    assert data["summary"]["scripted"] is True


def test_unknown_agent_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown agent"):
        run_demo("gpt", out_dir=tmp_path)
