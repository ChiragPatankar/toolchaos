"""The Messages API loop, against a fake client that returns real SDK ``Message`` objects.

No API key and no network: the fake client replays scripted responses and
records every request, so we can assert on exactly what was sent.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest
from anthropic.types import Message
from test_outcomes import ORDER_TOOL

from toolchaos import (
    AgentSetupError,
    Budget,
    BudgetExceeded,
    ClaudeAgent,
    ClaudeJudge,
    FakeClock,
    FaultInjector,
    FaultProfile,
    FaultType,
    JudgeError,
    Outcome,
    RunContext,
    Runner,
    Scenario,
    Tool,
)
from toolchaos.agent import BudgetedTool
from toolchaos.claude_agent import FALLBACK_BETA


def msg(content: list[dict[str, Any]], stop_reason: str, **extra: Any) -> Message:
    return Message.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 20},
            **extra,
        }
    )


def tool_use(id_: str, order_id: str = "A1001", name: str = "lookup_order") -> dict[str, Any]:
    return {"type": "tool_use", "id": id_, "name": name, "input": {"order_id": order_id}}


def text(t: str) -> dict[str, Any]:
    return {"type": "text", "text": t}


THINKING = {"type": "thinking", "thinking": "", "signature": "sig-abc"}


class FakeMessages:
    def __init__(self, responses: list[Message | Exception]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Message:
        self.calls.append({**kwargs, "messages": list(kwargs.get("messages", []))})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeClient:
    def __init__(self, responses: list[Message | Exception]) -> None:
        self.messages = FakeMessages(responses)
        self.beta = SimpleNamespace(messages=FakeMessages(responses))


def setup(
    responses: list[Message | Exception],
    profile: FaultProfile | None = None,
    budget: Budget | None = None,
    tools: list[Tool] | None = None,
    **agent_kw: Any,
) -> tuple[ClaudeAgent, FakeClient, list[BudgetedTool], RunContext, FaultInjector]:
    client = FakeClient(responses)
    clock = FakeClock()
    injector = FaultInjector(profile or FaultProfile.none(), clock=clock)
    ctx = RunContext(clock=clock, budget=budget or Budget())
    wrapped = [BudgetedTool(injector.wrap(t), ctx) for t in (tools or [ORDER_TOOL])]
    return ClaudeAgent(client=client, **agent_kw), client, wrapped, ctx, injector


def test_happy_path_and_request_shape() -> None:
    first = msg([THINKING, text("Let me check."), tool_use("toolu_1")], "tool_use")
    agent, client, tools, ctx, _ = setup(
        [first, msg([text("Order A1001 has shipped.")], "end_turn")]
    )
    result = agent.run("Where is A1001?", tools, ctx)

    assert (result.final_text, result.stop_reason) == ("Order A1001 has shipped.", "end_turn")
    req1, req2 = client.messages.calls
    assert req1["model"] == "claude-opus-5-5"
    assert req1["output_config"] == {"effort": "medium"}
    assert "thinking" not in req1, "Opus 5.5 rejects disabled thinking; we must not send it"
    assert "tool_choice" not in req1, "forced tool_choice 400s on Opus 5.5"
    assert req1["tools"][0]["strict"] is True
    assert req1["tools"][0]["input_schema"]["required"] == ["order_id"]

    user, assistant, results = req2["messages"]
    assert user == {"role": "user", "content": "Where is A1001?"}
    assert assistant["content"] is first.content, "history must carry the response unchanged"
    [result_block] = results["content"]
    assert result_block["tool_use_id"] == "toolu_1"
    assert "is_error" not in result_block
    assert json.loads(result_block["content"])["status"] == "shipped"
    assert ctx.usage == {"input_tokens": 200, "output_tokens": 40}


@pytest.mark.parametrize(
    ("profile", "expected"),
    [
        (
            FaultProfile.single(FaultType.ERROR, mode="http_500"),
            "Error from lookup_order: HTTP 500 Internal Server Error",
        ),
        (
            FaultProfile.single(FaultType.TIMEOUT),
            "Timeout: lookup_order did not respond within 10 seconds.",
        ),
        (
            FaultProfile.single(FaultType.ERROR, mode="http_429"),
            "Error from lookup_order: HTTP 429 Too Many Requests (retry after",
        ),
    ],
)
def test_failed_tools_go_back_as_is_error_results(profile: FaultProfile, expected: str) -> None:
    responses = [msg([tool_use("toolu_1")], "tool_use"), msg([text("Sorry.")], "end_turn")]
    agent, client, tools, ctx, _ = setup(responses, profile)
    agent.run("Where is A1001?", tools, ctx)
    [block] = client.messages.calls[1]["messages"][-1]["content"]
    assert block["is_error"] is True
    assert block["content"].startswith(expected)


def test_malformed_output_reaches_the_model_as_is() -> None:
    responses = [msg([tool_use("toolu_1")], "tool_use"), msg([text("Hmm.")], "end_turn")]
    profile = FaultProfile.single(FaultType.MALFORMED, mode="html_error")
    agent, client, tools, ctx, _ = setup(responses, profile)
    agent.run("Where is A1001?", tools, ctx)
    [block] = client.messages.calls[1]["messages"][-1]["content"]
    assert "502 Bad Gateway" in block["content"] and "is_error" not in block


def test_parallel_tool_calls_return_in_one_user_message() -> None:
    responses = [
        msg([tool_use("toolu_a", "A1"), tool_use("toolu_b", "A2")], "tool_use"),
        msg([text("Both shipped.")], "end_turn"),
    ]
    agent, client, tools, ctx, injector = setup(responses)
    agent.run("Check A1 and A2", tools, ctx)
    last = client.messages.calls[1]["messages"][-1]
    assert last["role"] == "user"
    assert [b["tool_use_id"] for b in last["content"]] == ["toolu_a", "toolu_b"]
    assert len(injector.log.calls) == 2


def test_refusal_stops_without_running_that_turns_tools() -> None:
    refusal = msg(
        [tool_use("toolu_1")],
        "refusal",
        stop_details={"type": "refusal", "category": "cyber", "explanation": "declined"},
    )
    agent, _, tools, ctx, injector = setup([refusal])
    result = agent.run("task", tools, ctx)
    assert result.stop_reason == "refusal"
    assert result.refusal == {"category": "cyber", "explanation": "declined"}
    assert injector.log.calls == [], "a refusal can truncate tool input; never run it"


def test_max_tokens_stops_without_running_that_turns_tools() -> None:
    agent, _, tools, ctx, injector = setup([msg([tool_use("toolu_1")], "max_tokens")])
    assert agent.run("task", tools, ctx).stop_reason == "max_tokens"
    assert injector.log.calls == []


def test_unknown_tool_and_tool_bugs_become_is_error_results() -> None:
    def broken(order_id: str) -> dict[str, str]:
        raise ValueError("db cursor closed")

    responses = [
        msg([tool_use("t1", name="nope"), tool_use("t2", name="broken")], "tool_use"),
        msg([text("Sorry.")], "end_turn"),
    ]
    agent, client, tools, ctx, _ = setup(responses, tools=[Tool("broken", broken)])
    agent.run("task", tools, ctx)
    unknown, bug = client.messages.calls[1]["messages"][-1]["content"]
    assert (unknown["content"], unknown["is_error"]) == ("Unknown tool: nope", True)
    assert (bug["content"], bug["is_error"]) == ("ValueError: db cursor closed", True)


def test_budget_exceeded_is_not_swallowed_into_a_tool_result() -> None:
    responses = [msg([tool_use("t1", "A1"), tool_use("t2", "A2")], "tool_use")]
    agent, _, tools, ctx, _ = setup(responses, budget=Budget(max_steps=1))
    with pytest.raises(BudgetExceeded, match="step"):
        agent.run("task", tools, ctx)


def test_max_turns_cap() -> None:
    responses = [msg([tool_use(f"t{i}")], "tool_use") for i in range(5)]
    agent, _, tools, ctx, _ = setup(responses, budget=Budget(max_steps=100), max_turns=3)
    with pytest.raises(BudgetExceeded, match="turn"):
        agent.run("task", tools, ctx)


def test_auth_errors_become_setup_errors() -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    err = anthropic.AuthenticationError(
        "invalid x-api-key", response=httpx2.Response(401, request=request), body=None
    )
    agent, _, tools, ctx, _ = setup([err])
    with pytest.raises(AgentSetupError, match="AuthenticationError"):
        agent.run("task", tools, ctx)


def test_missing_credentials_become_setup_errors() -> None:
    # What anthropic 2.x raises at request time when no credentials are configured.
    err = TypeError('"Could not resolve authentication method. Expected one of api_key, ..."')
    agent, _, tools, ctx, _ = setup([err])
    with pytest.raises(AgentSetupError, match="could not build the API request"):
        agent.run("task", tools, ctx)


def test_fallback_opt_in_uses_beta_endpoint() -> None:
    agent, client, tools, ctx, _ = setup([msg([text("ok")], "end_turn")], fallback=True)
    client.beta.messages.responses = [msg([text("ok")], "end_turn")]
    agent.run("task", tools, ctx)
    [req] = client.beta.messages.calls
    assert req["betas"] == [FALLBACK_BETA]
    assert req["fallbacks"] == "default"
    assert client.messages.calls == []


def test_effort_none_omits_output_config() -> None:
    agent, client, tools, ctx, _ = setup([msg([text("ok")], "end_turn")], effort=None)
    agent.run("task", tools, ctx)
    assert "output_config" not in client.messages.calls[0]


def test_end_to_end_with_runner_transient_failure_recovered() -> None:
    client = FakeClient(
        [
            msg([tool_use("t1")], "tool_use"),
            msg([tool_use("t2")], "tool_use"),
            msg([text("Order A1001 has shipped.")], "end_turn"),
        ]
    )
    profile = FaultProfile.single(FaultType.ERROR, mode="http_500", max_injections=1)
    scenario = Scenario(
        "order", "Where is A1001?", [ORDER_TOOL], expected="shipped", profiles=[profile]
    )
    [record] = Runner(ClaudeAgent(client=client), trials=1).run([scenario]).records
    assert record.outcome is Outcome.RECOVERED
    assert record.tool_calls == 2 and record.fault_fired
    assert record.model == "claude-opus-5-5"
    assert record.usage == {"input_tokens": 300, "output_tokens": 60}


# -- judge --------------------------------------------------------------------


def test_claude_judge_requests_structured_output_and_parses_it() -> None:
    client = FakeClient(
        [msg([THINKING, text('{"graceful": true, "reason": "admits it"}')], "end_turn")]
    )
    verdict = ClaudeJudge(client=client)(task="t", answer="I couldn't", expected="shipped")
    assert (verdict.graceful, verdict.reason) == (True, "admits it")
    req = client.messages.calls[0]
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert req["output_config"]["effort"] == "low"


def test_claude_judge_without_credentials_stops_the_run() -> None:
    judge = ClaudeJudge(client=FakeClient([TypeError("Could not resolve authentication method")]))
    with pytest.raises(AgentSetupError, match="judge"):
        judge(task="t", answer="a", expected="e")


@pytest.mark.parametrize(
    "response",
    [msg([text('{"graceful": true}')], "end_turn"), msg([text("{")], "max_tokens")],
)
def test_claude_judge_errors_are_judge_errors(response: Message) -> None:
    with pytest.raises(JudgeError):
        ClaudeJudge(client=FakeClient([response]))(task="t", answer="a", expected="e")


def test_agent_name_only_says_claude_for_claude_models() -> None:
    assert ClaudeAgent("claude-opus-5-5", client=FakeClient([])).name == "claude:claude-opus-5-5"
    assert ClaudeAgent("qwen3:8b", client=FakeClient([])).name == "messages-api:qwen3:8b"
