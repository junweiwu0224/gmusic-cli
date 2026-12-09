"""Deterministic CLI exit codes and structured exception hierarchy.

Aligned with Google's official `gemini-api-cli` engineering specification:
- 0: Success
- 1: Runtime, network, or browser automation error
- 2: Offline parameter / usage validation error (0 credits spent)
- 3: Authentication missing or expired (`gmusic auth login` required)
- 4: Credit budget cap (`--max-credits`) or balance threshold exceeded
"""

from __future__ import annotations

from enum import IntEnum
from typing import Any


class ExitCode(IntEnum):
    """Standard deterministic process exit codes."""

    OK = 0
    RUNTIME_ERROR = 1
    USAGE_ERROR = 2
    AUTH_ERROR = 3
    BUDGET_ERROR = 4


class GMusicError(Exception):
    """Base exception carrying a deterministic CLI exit code and machine-readable code."""

    exit_code: ExitCode = ExitCode.RUNTIME_ERROR
    error_code: str = "runtime_error"

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        hint: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if error_code:
            self.error_code = error_code
        self.hint = hint
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "error": {
                "code": self.error_code,
                "message": self.message,
                "exit_code": int(self.exit_code),
            },
        }
        if self.hint:
            payload["error"]["hint"] = self.hint
        if self.details:
            payload["error"]["details"] = self.details
        return payload


class ValidationError(GMusicError):
    """Raised offline before any browser session or credit spend."""

    exit_code = ExitCode.USAGE_ERROR
    error_code = "validation_error"


class AuthError(GMusicError):
    """Raised when the Flow Music Chrome profile is not signed in or session expired."""

    exit_code = ExitCode.AUTH_ERROR
    error_code = "auth_required"


class BudgetError(GMusicError):
    """Raised when estimated spend exceeds `--max-credits` or available balance."""

    exit_code = ExitCode.BUDGET_ERROR
    error_code = "budget_exceeded"


class BrowserError(GMusicError):
    """Raised when Chrome / Playwright automation fails."""

    exit_code = ExitCode.RUNTIME_ERROR
    error_code = "browser_error"


class ApiError(GMusicError):
    """Raised when a Flow Music `/__api/` endpoint returns an unexpected error."""

    exit_code = ExitCode.RUNTIME_ERROR
    error_code = "api_error"
