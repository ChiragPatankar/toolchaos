"""Exceptions a wrapped tool call can raise.

Each carries ``injected``: True when toolchaos caused the failure on purpose,
False when the real tool failed (for example it overran its deadline). The
runner needs that distinction to tell "the agent mishandled our fault" apart
from "the tool itself is broken".
"""

from __future__ import annotations


class ToolError(Exception):
    """Base class for failures surfaced by a wrapped tool call."""

    def __init__(self, message: str, *, tool: str, injected: bool) -> None:
        super().__init__(message)
        self.tool = tool
        self.injected = injected


class ToolTimeoutError(ToolError):
    """The call did not return within the tool's deadline."""

    def __init__(self, tool: str, deadline_s: float, *, injected: bool) -> None:
        super().__init__(f"{tool} timed out after {deadline_s:g}s", tool=tool, injected=injected)
        self.deadline_s = deadline_s


class ToolHTTPError(ToolError):
    """An HTTP-style failure from the service behind the tool (500, 429, ...)."""

    def __init__(
        self,
        tool: str,
        status: int,
        reason: str,
        *,
        injected: bool,
        retry_after_s: int | None = None,
    ) -> None:
        message = f"HTTP {status} {reason}"
        if retry_after_s is not None:
            message += f" (retry after {retry_after_s}s)"
        super().__init__(message, tool=tool, injected=injected)
        self.status = status
        self.retry_after_s = retry_after_s


class InjectedToolException(ToolError):
    """A generic exception raised from inside the tool, injected by toolchaos."""
