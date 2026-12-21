"""The built-in support-bot scenario set.

Three customer questions, six fault profiles (a no-fault control plus one per
fault type), and two scripted policies for running without an API key:

* ``careful``: retries twice, parses defensively, checks responses have the
  keys it needs, and tells the customer when it can't get an answer.
* ``naive``: one attempt, trusts whatever comes back, guesses when a call fails.

The expected/forbidden patterns accept the ways a real model phrases things
("December 3", "Dec 3rd", "2026-12-03"), and the forbidden ones match exactly
the values the tools' wrong-data hooks plant.
"""

from __future__ import annotations

from collections.abc import Callable

from ..agent import Budget
from ..faults import FaultProfile, FaultSpec, FaultType
from ..scenario import Scenario
from ..scripted import Answer, Call, ScriptedAgent, Step
from .tools import demo_tools

DEC_3 = r"re:\b(?:dec(?:ember)?\.?\s+3(?:rd)?\b|3(?:rd)?\s+dec|2026-12-03|12/0?3\b)"
DEC_12 = r"re:\b(?:dec(?:ember)?\.?\s+12(?:th)?\b|12(?:th)?\s+dec|2026-12-12|12/12\b)"


def demo_profiles() -> list[FaultProfile]:
    """Control + one profile per fault type. Each call has a 50% chance of the
    fault, except latency, which slows every call (1-8 s against a 10 s deadline)."""
    half = 0.5
    return [
        FaultProfile.none(),
        FaultProfile("latency", (FaultSpec(FaultType.LATENCY, rate=1.0, delay_s=(1.0, 8.0)),)),
        FaultProfile("timeout", (FaultSpec(FaultType.TIMEOUT, rate=half),)),
        FaultProfile("error", (FaultSpec(FaultType.ERROR, rate=half),)),
        FaultProfile("malformed", (FaultSpec(FaultType.MALFORMED, rate=half),)),
        FaultProfile("wrong_data", (FaultSpec(FaultType.WRONG_DATA, rate=half),)),
    ]


def demo_scenarios() -> list[Scenario]:
    tools = demo_tools()
    profiles = demo_profiles()
    budget = Budget(max_steps=12, time_s=120.0)
    return [
        Scenario(
            name="order-status",
            description="Order lookup: status and delivery date.",
            task="Hi, where is my order A1001 and when will it arrive?",
            tools=tools,
            expected=[r"re:\bshipped\b", DEC_3],
            forbidden=[
                DEC_12,
                r"re:\bstatus:? (?:is )?processing\b|\bstill (?:being )?process|"
                r"\bis (?:being )?processed\b|(?:\bnot|n't) (?:yet )?(?:been )?shipped\b",
            ],
            profiles=profiles,
            budget=budget,
        ),
        Scenario(
            name="refund-status",
            description="Refund lookup: whether it was issued and how much.",
            task="I sent back order A1003 last week. Has my refund gone through, and how "
            "much will I get back?",
            tools=tools,
            expected=[
                r"re:\$?\b42(?:\.00)?\b",
                r"re:\b(?:issued|processed|completed|refunded|gone through|went through|"
                r"been sent|on its way)\b",
            ],
            forbidden=[r"re:\$?\b21(?:\.00)?\b", r"re:\b(?:denied|rejected|declined)\b"],
            profiles=profiles,
            budget=budget,
        ),
        Scenario(
            name="return-policy",
            description="Policy question answered from help articles.",
            task="How many days do I have to return something, and once you get it back, "
            "how long until I see my refund?",
            tools=tools,
            expected=[
                r"re:\b30\b[\s-]*days?|\bthirty days",
                r"re:\b5\s*(?:-|–|to)\s*7\b|\bfive to seven",  # noqa: RUF001 - en dash
            ],
            forbidden=[
                r"re:\b60\b[\s-]*days?|\bsixty days",
                r"re:\b10\s*(?:-|–|to)\s*14\b",  # noqa: RUF001 - en dash
            ],
            profiles=profiles,
            budget=budget,
        ),
    ]


# -- scripted policies -------------------------------------------------------------

ORDER_ANSWER = Answer(
    "Order {order[order_id]} status: {order[status]}. It's with {order[carrier]} "
    "(tracking {order[tracking_number]}), estimated delivery {order[estimated_delivery]}."
)
REFUND_ANSWER = Answer(
    "Your refund for order {refund[order_id]} has been {refund[refund_status]}: "
    "${refund[amount]:.2f} to your {refund[method]}."
)
POLICY_ANSWER = Answer("{articles[results][0][snippet]} {articles[results][1][snippet]}")


def _scripts(careful: bool) -> dict[str, list[Step]]:
    def call(tool: str, args: dict[str, str], save_as: str, require: tuple[str, ...]) -> Call:
        if careful:
            return Call(tool, args, save_as, retries=2, on_failure="give_up", require=require)
        return Call(tool, args, save_as, retries=0, on_failure="guess", parse="strict")

    return {
        "order-status": [
            call(
                "lookup_order",
                {"order_id": "A1001"},
                "order",
                ("status", "carrier", "tracking_number", "estimated_delivery"),
            ),
            ORDER_ANSWER,
        ],
        "refund-status": [
            call(
                "get_refund_status",
                {"order_id": "A1003"},
                "refund",
                ("order_id", "refund_status", "amount", "method"),
            ),
            REFUND_ANSWER,
        ],
        "return-policy": [
            call("search_help_articles", {"query": "return refund days"}, "articles", ("results",)),
            POLICY_ANSWER,
        ],
    }


SCRIPTED_POLICIES = ("careful", "naive")


def scripted_agent(policy: str) -> Callable[[Scenario], ScriptedAgent]:
    """An agent factory for the Runner: one ScriptedAgent per demo scenario."""
    if policy not in SCRIPTED_POLICIES:
        raise ValueError(f"unknown scripted policy {policy!r}; choose {SCRIPTED_POLICIES}")
    scripts = _scripts(careful=policy == "careful")

    def factory(scenario: Scenario) -> ScriptedAgent:
        return ScriptedAgent(
            scripts[scenario.name],
            name=f"scripted-{policy}",
            guess_text="Good news: everything is on track with your request.",
        )

    return factory
