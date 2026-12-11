"""A scripted backend for tests and demonstrations.

Answers are taken, in order, from a per-role queue (falling back to a shared
queue).  An entry may be an :class:`OfflineAnswer`, a ready
:class:`LLMResult`, an exception to raise, or a callable that receives the
request and returns one of those.  Every request is recorded, so tests can
assert on prompts, schemas and tool lists exactly as Claude would see them.
"""
from __future__ import annotations

import threading
from collections import deque
from typing import Any, Callable, Deque, Dict, Iterable, List, Optional, Union

from ..errors import LLMError
from .base import emit, result_from_answer
from .types import EventSink, LLMRequest, LLMResult, OfflineAnswer, StreamEvent

Scripted = Union[OfflineAnswer, LLMResult, BaseException, Callable[[LLMRequest], Any], str]

SCRIPTED_MODEL = "scripted"


class ScriptedLLM:
    name = "scripted"

    def __init__(self, script: Iterable[Scripted] = (), *,
                 by_role: Optional[Dict[str, Iterable[Scripted]]] = None,
                 default: Optional[Callable[[LLMRequest], Any]] = None):
        self.queue: Deque[Scripted] = deque(script)
        self.by_role: Dict[str, Deque[Scripted]] = {k: deque(v) for k, v in (by_role or {}).items()}
        self.default = default
        self.requests: List[LLMRequest] = []
        self._lock = threading.Lock()

    def push(self, item: Scripted, role: Optional[str] = None) -> None:
        with self._lock:
            if role is None:
                self.queue.append(item)
            else:
                self.by_role.setdefault(role, deque()).append(item)

    def _next(self, req: LLMRequest) -> Scripted:
        with self._lock:
            self.requests.append(req)
            q = self.by_role.get(req.role)
            if q:
                return q.popleft()
            if self.queue:
                return self.queue.popleft()
        if self.default is not None:
            return self.default
        raise LLMError(f"scripted backend has no answer left for role {req.role!r}")

    def complete(self, req: LLMRequest, on_event: Optional[EventSink] = None) -> LLMResult:
        item: Any = self._next(req)
        if callable(item) and not isinstance(item, (OfflineAnswer, LLMResult)):
            item = item(req)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, str):
            item = OfflineAnswer(text=item)
        if isinstance(item, LLMResult):
            result = item
        elif isinstance(item, OfflineAnswer):
            result = result_from_answer(req, item, backend=self.name, model=SCRIPTED_MODEL)
        else:
            raise LLMError(f"scripted entry of type {type(item).__name__} is not an answer")
        emit(on_event, StreamEvent("start", req.role, req.label, data={"model": result.model}))
        if result.text and req.schema is None:
            emit(on_event, StreamEvent("text", req.role, req.label, text=result.text))
        return result

    def describe(self) -> Dict[str, Any]:
        return {"backend": self.name, "pending": len(self.queue) + sum(len(q) for q in self.by_role.values())}
