"""toolchaos: chaos testing for LLM agents."""

from .clock import Clock, FakeClock, RealClock
from .errors import InjectedToolException, ToolError, ToolHTTPError, ToolTimeoutError
from .faults import FaultProfile, FaultSpec, FaultType, ProfileError
from .injector import CallRecord, ChaosTool, FaultEvent, FaultInjector, FaultLog, Tool

__version__ = "0.1.0"

__all__ = [
    "CallRecord",
    "ChaosTool",
    "Clock",
    "FakeClock",
    "FaultEvent",
    "FaultInjector",
    "FaultLog",
    "FaultProfile",
    "FaultSpec",
    "FaultType",
    "InjectedToolException",
    "ProfileError",
    "RealClock",
    "Tool",
    "ToolError",
    "ToolHTTPError",
    "ToolTimeoutError",
    "__version__",
]
