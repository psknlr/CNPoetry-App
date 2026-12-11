"""Typed exceptions.

Every error a caller can act on has its own class and a stable ``code`` so that
HTTP / MCP / CLI front-ends can render it without string matching.
"""
from __future__ import annotations

from typing import Any, Dict, Optional


class TuiqiaoError(Exception):
    """Base class for all Tuiqiao errors."""

    code = "TUIQIAO_ERROR"
    recoverable = True

    def __init__(self, message: str, *, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"code": self.code, "message": self.message,
                               "recoverable": self.recoverable}
        if self.details:
            out["details"] = {k: _plain(v) for k, v in self.details.items()}
        return out


def _plain(value: Any) -> Any:
    """Details may hold rich objects (e.g. usage records); render them as plain data."""
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        return to_dict()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


class KnowledgeBaseUnavailable(TuiqiaoError):
    """CNPoetry-Hermes could not be located or its assets are not built."""

    code = "KNOWLEDGE_BASE_UNAVAILABLE"
    recoverable = False


class InvalidRequest(TuiqiaoError):
    """The caller supplied an invalid or contradictory request."""

    code = "INVALID_REQUEST"


class UnknownForm(InvalidRequest):
    code = "UNKNOWN_FORM"


class UnknownMood(InvalidRequest):
    code = "UNKNOWN_MOOD"


class RhymeError(InvalidRequest):
    code = "RHYME_ERROR"


class LLMError(TuiqiaoError):
    """A language-model call failed in a way the caller should know about."""

    code = "LLM_ERROR"


class LLMRefusal(LLMError):
    """The model declined the request (``stop_reason == "refusal"``)."""

    code = "LLM_REFUSAL"


class LLMOutputError(LLMError):
    """The model answered, but the output could not be parsed or validated."""

    code = "LLM_OUTPUT_ERROR"


class LLMUnavailable(LLMError):
    """The model backend cannot be used: credentials, permissions, model id or network."""

    code = "LLM_UNAVAILABLE"
    recoverable = False


class LLMRateLimited(LLMError):
    """The API kept answering 429/529 after the SDK's own retries."""

    code = "LLM_RATE_LIMITED"


class BudgetExceeded(TuiqiaoError):
    code = "BUDGET_EXCEEDED"
