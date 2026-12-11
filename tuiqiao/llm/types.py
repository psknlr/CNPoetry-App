"""Backend-neutral request/response types for language-model calls.

Every pipeline stage builds one :class:`LLMRequest`.  A request carries two
views of the same task:

* ``system`` + ``messages`` (+ ``schema`` / ``tools``) — the prompt a real
  model reads;
* ``task`` — the same task as structured data, which the deterministic
  offline backend acts on directly.

Every backend answers with an :class:`LLMResult`, so the composition loop,
the agent and the tests run one code path whichever backend is configured.
"""
from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..errors import BudgetExceeded


@dataclass(frozen=True)
class SystemBlock:
    """One block of the system prompt.

    ``cache=True`` places an explicit prompt-cache breakpoint after the block.
    Put stable content (instructions, form rules, retrieved exemplars) first
    and mark the last stable block, so repeated calls in one run reuse it.
    """

    text: str
    cache: bool = False


@dataclass(frozen=True)
class ToolSpec:
    """A client tool, described once and exported to every front-end."""

    name: str
    description: str
    input_schema: Dict[str, Any]
    strict: bool = True


@dataclass
class ToolCall:
    id: str
    name: str
    input: Any
    #: Why the input cannot be used (schema violation, truncation); empty when valid.
    invalid_reason: str = ""
    #: The input exactly as streamed, kept when it is not valid JSON.
    raw: str = ""

    def to_dict(self) -> Dict[str, Any]:
        out = {"id": self.id, "name": self.name, "input": self.input}
        if self.invalid_reason:
            out["invalid_reason"] = self.invalid_reason
        return out


@dataclass
class LLMRequest:
    role: str
    system: Sequence[SystemBlock] = ()
    messages: List[Dict[str, Any]] = field(default_factory=list)
    #: JSON schema for a structured answer (``output_config.format``).
    schema: Optional[Dict[str, Any]] = None
    tools: Sequence[ToolSpec] = ()
    #: Structured statement of the task for deterministic backends.
    task: Optional[Dict[str, Any]] = None
    stream: bool = True
    max_tokens: Optional[int] = None
    effort: Optional[str] = None
    model: Optional[str] = None
    #: Short label for logs and the event stream, e.g. ``draft#2``.
    label: str = ""
    #: Top-level automatic prompt caching for multi-turn loops.
    cache_conversation: bool = False

    def tool(self, name: str) -> Optional[ToolSpec]:
        for spec in self.tools:
            if spec.name == name:
                return spec
        return None


@dataclass
class StreamEvent:
    """Progress emitted while a call runs (for live UIs and logs).

    ``kind`` is one of ``start`` (model chosen), ``thinking``, ``text``,
    ``tool_use``, ``tool_input``, ``fallback`` (a refusal moved the call to
    another model) and ``retry``.
    """

    kind: str
    role: str
    label: str = ""
    text: str = ""
    data: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"kind": self.kind, "role": self.role}
        if self.label:
            out["label"] = self.label
        if self.text:
            out["text"] = self.text
        if self.data:
            out["data"] = self.data
        return out


EventSink = Callable[[StreamEvent], None]


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cost_usd: float = 0.0
    #: False when a model's price was unknown and the default was assumed.
    cost_exact: bool = True
    calls: int = 0

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_input_tokens += other.cache_read_input_tokens
        self.cache_creation_input_tokens += other.cache_creation_input_tokens
        self.cost_usd += other.cost_usd
        self.cost_exact = self.cost_exact and other.cost_exact
        self.calls += other.calls

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["cost_usd"] = round(self.cost_usd, 6)
        return d


@dataclass(frozen=True)
class FallbackSwitch:
    """A refusal on ``from_model`` handed the call to ``to_model``."""

    from_model: str
    to_model: str


@dataclass
class LLMResult:
    role: str
    backend: str
    #: The model that produced the message (after any fallback).
    model: str
    requested_model: str
    text: str = ""
    #: Parsed structured answer when the request carried a schema.
    data: Any = None
    #: Problems found by local validation of ``data`` (constraints the API does not enforce).
    schema_errors: List[str] = field(default_factory=list)
    tool_calls: List[ToolCall] = field(default_factory=list)
    stop_reason: str = "end_turn"
    #: Assistant content blocks as they must be echoed back in a follow-up request.
    content: List[Dict[str, Any]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    switches: List[FallbackSwitch] = field(default_factory=list)
    served_by_fallback: bool = False
    effort: str = ""
    latency_ms: float = 0.0
    attempts: int = 1
    label: str = ""

    @property
    def truncated(self) -> bool:
        return self.stop_reason in ("max_tokens", "model_context_window_exceeded")

    def assistant_message(self) -> Dict[str, Any]:
        return {"role": "assistant", "content": list(self.content)}

    def provenance(self) -> Dict[str, Any]:
        """Who wrote this, and at what cost — for the provenance card."""
        out: Dict[str, Any] = {
            "role": self.role, "backend": self.backend, "model": self.model,
            "stop_reason": self.stop_reason, "usage": self.usage.to_dict(),
            "latency_ms": round(self.latency_ms, 1),
        }
        if self.effort:
            out["effort"] = self.effort
        if self.label:
            out["label"] = self.label
        if self.model != self.requested_model:
            out["requested_model"] = self.requested_model
        if self.switches or self.served_by_fallback:
            out["fallback"] = {
                "served_by_fallback": self.served_by_fallback,
                "switches": [{"from": s.from_model, "to": s.to_model} for s in self.switches],
            }
        if self.attempts > 1:
            out["attempts"] = self.attempts
        return out


@dataclass(frozen=True)
class Budget:
    """Ceilings for one run; ``None`` means unlimited."""

    max_usd: Optional[float] = None
    max_calls: Optional[int] = None


class Meter:
    """Thread-safe accumulator of usage for one run (drafts run in parallel)."""

    def __init__(self, budget: Optional[Budget] = None):
        self.budget = budget or Budget()
        self.total = Usage()
        self.by_role: Dict[str, Usage] = {}
        self.records: List[Dict[str, Any]] = []
        self._lock = threading.Lock()
        self._started = time.monotonic()

    def check(self) -> None:
        """Raise :class:`BudgetExceeded` before a call that the budget no longer allows."""
        b = self.budget
        with self._lock:
            if b.max_usd is not None and b.max_usd > 0 and self.total.cost_usd >= b.max_usd:
                raise BudgetExceeded(
                    f"estimated spend ${self.total.cost_usd:.4f} reached the ${b.max_usd:.2f} budget",
                    details={"spent_usd": round(self.total.cost_usd, 6), "budget_usd": b.max_usd})
            if b.max_calls is not None and self.total.calls >= b.max_calls:
                raise BudgetExceeded(
                    f"{self.total.calls} model calls reached the limit of {b.max_calls}",
                    details={"calls": self.total.calls, "max_calls": b.max_calls})

    def record(self, result: LLMResult) -> None:
        with self._lock:
            self.total.add(result.usage)
            self.by_role.setdefault(result.role, Usage()).add(result.usage)
            self.records.append(result.provenance())

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "total": self.total.to_dict(),
                "by_role": {k: v.to_dict() for k, v in sorted(self.by_role.items())},
                "calls": list(self.records),
                "wall_ms": round((time.monotonic() - self._started) * 1000, 1),
            }


@dataclass
class OfflineAnswer:
    """What a deterministic handler (or a test script) returns for a request."""

    text: str = ""
    data: Any = None
    tool_calls: List[Tuple[str, Dict[str, Any]]] = field(default_factory=list)
    stop_reason: str = ""
    model: str = ""


def text_of(content: Sequence[Dict[str, Any]]) -> str:
    """Concatenate the text blocks of a content list.

    After a mid-stream fallback the second model continues the first model's
    partial text, so the full answer is the concatenation of every text block.
    """
    return "".join(b.get("text", "") for b in content if b.get("type") == "text")
