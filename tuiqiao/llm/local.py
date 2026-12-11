"""Deterministic offline backend.

The offline backend answers the same :class:`~tuiqiao.llm.types.LLMRequest`
objects as Claude, but acts on their structured ``task`` instead of the
prompt.  Each pipeline role has a handler, registered by the module that owns
the role's logic (``tuiqiao.compose.offline`` for the composition stages,
``tuiqiao.agent.offline`` for the agent's tool-calling policy).  Handlers must
return answers that satisfy the request's schema: a mismatch is a bug and is
raised, never papered over.

Offline output is deterministic for a given request, so it is also the
backend of the test-suite and of reproducible benchmarks.
"""
from __future__ import annotations

import importlib
import threading
import time
from typing import Any, Callable, Dict, Optional

from ..errors import LLMError, LLMOutputError
from .base import emit, result_from_answer
from .types import EventSink, LLMRequest, LLMResult, OfflineAnswer, StreamEvent

LocalHandler = Callable[[LLMRequest], OfflineAnswer]

LOCAL_MODEL = "tuiqiao-local"

_REGISTRY: Dict[str, LocalHandler] = {}
_DEFAULT_MODULES = ("tuiqiao.compose.offline", "tuiqiao.agent.offline")
_loaded = False
_lock = threading.Lock()


def register_local_handler(role: str) -> Callable[[LocalHandler], LocalHandler]:
    """Decorator: register the offline handler for ``role``."""

    def deco(fn: LocalHandler) -> LocalHandler:
        _REGISTRY[role] = fn
        return fn

    return deco


def _load_defaults() -> None:
    global _loaded
    if _loaded:
        return
    with _lock:
        if _loaded:
            return
        for name in _DEFAULT_MODULES:
            try:
                importlib.import_module(name)
            except ModuleNotFoundError as exc:
                if exc.name != name:      # a real import error inside the module
                    raise
        _loaded = True


class LocalLLM:
    name = "local"

    def __init__(self, handlers: Optional[Dict[str, LocalHandler]] = None):
        self.handlers = dict(handlers or {})

    def _handler(self, role: str) -> LocalHandler:
        handler = self.handlers.get(role) or _REGISTRY.get(role)
        if handler is None:
            _load_defaults()
            handler = _REGISTRY.get(role)
        if handler is None:
            raise LLMError(f"the offline backend has no handler for role {role!r}")
        return handler

    def complete(self, req: LLMRequest, on_event: Optional[EventSink] = None) -> LLMResult:
        started = time.monotonic()
        emit(on_event, StreamEvent("start", req.role, req.label, data={"model": LOCAL_MODEL}))
        answer = self._handler(req.role)(req)
        result = result_from_answer(req, answer, backend=self.name, model=LOCAL_MODEL)
        if result.schema_errors:
            raise LLMOutputError(
                f"offline handler for {req.role!r} broke its schema: {result.schema_errors[:3]}",
                details={"role": req.role})
        if result.text and req.schema is None:
            emit(on_event, StreamEvent("text", req.role, req.label, text=result.text))
        for call in result.tool_calls:
            emit(on_event, StreamEvent("tool_use", req.role, req.label,
                                       data={"id": call.id, "name": call.name}))
        result.latency_ms = (time.monotonic() - started) * 1000
        return result

    def describe(self) -> Dict[str, Any]:
        _load_defaults()
        roles = sorted(set(_REGISTRY) | set(self.handlers))
        return {"backend": self.name, "model": LOCAL_MODEL, "roles": roles,
                "note": "deterministic offline engine: corpus retrieval, mood palettes, "
                        "prosody templates and verifier-guided substitution"}
