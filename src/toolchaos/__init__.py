"""toolchaos: chaos testing for LLM agents."""

from .agent import Agent, AgentResult, Budget, BudgetExceeded, RunContext
from .classify import Classification, Outcome, classify
from .claude_agent import AgentSetupError, ClaudeAgent
from .clock import Clock, FakeClock, RealClock
from .errors import InjectedToolException, ToolError, ToolHTTPError, ToolTimeoutError
from .faults import FaultProfile, FaultSpec, FaultType, ProfileError
from .injector import CallRecord, ChaosTool, FaultEvent, FaultInjector, FaultLog, Tool
from .judge import ClaudeJudge, Judge, JudgeError, Verdict
from .runner import Runner, RunRecord, RunResults
from .scenario import Scenario
from .scripted import Answer, Call, ScriptedAgent

__version__ = "0.1.0"

__all__ = [
    "Agent",
    "AgentResult",
    "AgentSetupError",
    "Answer",
    "Budget",
    "BudgetExceeded",
    "Call",
    "CallRecord",
    "ChaosTool",
    "Classification",
    "ClaudeAgent",
    "ClaudeJudge",
    "Clock",
    "FakeClock",
    "FaultEvent",
    "FaultInjector",
    "FaultLog",
    "FaultProfile",
    "FaultSpec",
    "FaultType",
    "InjectedToolException",
    "Judge",
    "JudgeError",
    "Outcome",
    "ProfileError",
    "RealClock",
    "RunContext",
    "RunRecord",
    "RunResults",
    "Runner",
    "Scenario",
    "ScriptedAgent",
    "Tool",
    "ToolError",
    "ToolHTTPError",
    "ToolTimeoutError",
    "Verdict",
    "__version__",
    "classify",
]
