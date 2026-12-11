"""The backend protocol, a per-run session wrapper and shared helpers."""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

from ..errors import LLMError, LLMOutputError
from .schema import validate
from .types import (
    Budget,
    EventSink,
    LLMRequest,
    LLMResult,
    Meter,
    OfflineAnswer,
    StreamEvent,
    ToolCall,
    Usage,
)

log = logging.getLogger("tuiqiao.llm")


@runtime_checkable
class LLM(Protocol):
    """A language-model backend."""

    name: str

    def complete(self, req: LLMRequest, on_event: Optional[EventSink] = None) -> LLMResult:
        """Run one request to completion (one assistant turn)."""
        ...

    def describe(self) -> Dict[str, Any]:
        """Configuration summary for ``tuiqiao doctor`` and provenance cards."""
        ...


def emit(on_event: Optional[EventSink], event: StreamEvent) -> None:
    """Deliver an event; a failing UI callback must never break a model call."""
    if on_event is None:
        return
    try:
        on_event(event)
    except Exception:  # pragma: no cover - defensive
        log.exception("event sink failed on %s", event.kind)


def validate_tool_call(req: LLMRequest, call: ToolCall) -> str:
    """Return why a tool call cannot run, or ``""`` when its input is valid."""
    spec = req.tool(call.name)
    if spec is None:
        return f"unknown tool {call.name!r}"
    if not isinstance(call.input, dict):
        return "tool input is not a JSON object"
    problems = validate(call.input, spec.input_schema)
    return "; ".join(problems)


def check_structured(req: LLMRequest, data: Any) -> List[str]:
    return validate(data, req.schema) if req.schema is not None else []


def result_from_answer(req: LLMRequest, answer: OfflineAnswer, *, backend: str,
                       model: str) -> LLMResult:
    """Turn a deterministic answer into an :class:`LLMResult` (offline and scripted backends)."""
    data = answer.data
    text = answer.text
    if req.schema is not None:
        if data is None and text:
            try:
                data = json.loads(text)
            except ValueError as exc:
                raise LLMOutputError(f"{backend} backend returned non-JSON for role {req.role}",
                                     details={"text": text[:500]}) from exc
        if data is None:
            raise LLMOutputError(f"{backend} backend returned no structured answer for role {req.role}")
        if not text:
            text = json.dumps(data, ensure_ascii=False)
    content: List[Dict[str, Any]] = []
    if text:
        content.append({"type": "text", "text": text})
    calls: List[ToolCall] = []
    # ids are unique within a conversation: the turn's position in it, then the call's
    turn = sum(1 for m in req.messages if m.get("role") == "assistant") + 1
    for i, (name, args) in enumerate(answer.tool_calls, 1):
        call = ToolCall(id=f"toolu_{backend}_{turn:02d}_{i:02d}", name=name, input=args)
        call.invalid_reason = validate_tool_call(req, call)
        calls.append(call)
        content.append({"type": "tool_use", "id": call.id, "name": name, "input": args})
    stop = answer.stop_reason or ("tool_use" if calls else "end_turn")
    return LLMResult(
        role=req.role, backend=backend, model=answer.model or model, requested_model=model,
        text=text, data=data, schema_errors=check_structured(req, data), tool_calls=calls,
        stop_reason=stop, content=content, usage=Usage(calls=1), label=req.label,
    )


class LLMSession:
    """One run's view of a backend: budget enforcement, usage meter, event sink.

    Backends stay stateless (beyond their HTTP client) so one backend instance
    can serve many concurrent runs; everything per-run lives here.
    """

    def __init__(self, llm: LLM, *, budget: Optional[Budget] = None,
                 on_event: Optional[EventSink] = None):
        self.llm = llm
        self.meter = Meter(budget)
        self.on_event = on_event

    @property
    def backend(self) -> str:
        return self.llm.name

    def complete(self, req: LLMRequest) -> LLMResult:
        self.meter.check()
        try:
            result = self.llm.complete(req, on_event=self.on_event)
        except LLMError as exc:
            usage = exc.details.get("usage") if isinstance(exc.details, dict) else None
            if isinstance(usage, Usage):
                failed = LLMResult(role=req.role, backend=self.llm.name,
                                   model=str(exc.details.get("model", "")),
                                   requested_model=str(exc.details.get("requested_model", "")),
                                   stop_reason=str(exc.details.get("stop_reason", "error")),
                                   usage=usage, label=req.label)
                self.meter.record(failed)
                exc.details["usage"] = usage.to_dict()
            raise
        self.meter.record(result)
        return result

    def emit(self, kind: str, role: str, *, label: str = "", text: str = "",
             data: Optional[Dict[str, Any]] = None) -> None:
        emit(self.on_event, StreamEvent(kind=kind, role=role, label=label, text=text,
                                        data=dict(data or {})))
