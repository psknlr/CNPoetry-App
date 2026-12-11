"""Language-model backends behind one interface.

* :class:`ClaudeLLM` — Claude through the official Anthropic SDK;
* :class:`LocalLLM` — deterministic offline engine (no network, no key);
* :class:`ScriptedLLM` — queued answers for tests.

Use :func:`get_llm` to obtain the configured backend and wrap it in an
:class:`LLMSession` per run for budgets, usage metering and live events.
"""
from __future__ import annotations

import threading
from typing import Dict, Optional

from ..config import Settings, get_settings
from ..errors import InvalidRequest
from .base import LLM, LLMSession, emit, result_from_answer, validate_tool_call
from .claude import ClaudeLLM, echo_safe
from .local import LOCAL_MODEL, LocalLLM, register_local_handler
from .schema import api_schema, object_schema, validate
from .scripted import ScriptedLLM
from .types import (
    Budget,
    EventSink,
    FallbackSwitch,
    LLMRequest,
    LLMResult,
    Meter,
    OfflineAnswer,
    StreamEvent,
    SystemBlock,
    ToolCall,
    ToolSpec,
    Usage,
    text_of,
)

_instances: Dict[str, LLM] = {}
_lock = threading.Lock()


def get_llm(backend: Optional[str] = None, settings: Optional[Settings] = None) -> LLM:
    """Return the backend named by ``backend`` or by the settings (``auto`` resolves).

    Instances are shared: the Claude client keeps one connection pool for the
    whole process and is safe to use from several threads.
    """
    settings = settings or get_settings()
    name = (backend or settings.resolve_backend()).lower()
    if name == "auto":
        name = settings.resolve_backend()
    if name == "scripted":
        raise InvalidRequest("the scripted backend is for tests: construct ScriptedLLM directly")
    if name not in ("claude", "local"):
        raise InvalidRequest(f"unknown LLM backend {name!r}; use claude, local or auto")
    key = f"{name}:{id(settings)}"
    with _lock:
        inst = _instances.get(key)
        if inst is None:
            inst = ClaudeLLM(settings) if name == "claude" else LocalLLM()
            _instances[key] = inst
    return inst


def reset_llm_cache() -> None:
    with _lock:
        _instances.clear()


__all__ = [
    "LLM", "LOCAL_MODEL", "Budget", "ClaudeLLM", "EventSink", "FallbackSwitch", "LLMRequest",
    "LLMResult", "LLMSession", "LocalLLM", "Meter", "OfflineAnswer", "ScriptedLLM",
    "StreamEvent", "SystemBlock", "ToolCall", "ToolSpec", "Usage", "api_schema", "echo_safe",
    "emit", "get_llm", "object_schema", "register_local_handler", "reset_llm_cache",
    "result_from_answer", "text_of", "validate", "validate_tool_call",
]
