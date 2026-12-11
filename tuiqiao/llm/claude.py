"""Claude backend, built on the official Anthropic Python SDK.

Request shape (per role, from :mod:`tuiqiao.config`):

* ``thinking: {"type": "adaptive"}`` on models that support it; depth is set
  with ``output_config.effort`` (sampling parameters are not accepted by
  current models, and assistant prefill is not used anywhere);
* structured answers through ``output_config.format`` (``json_schema``); the
  schema is normalised with the SDK's ``transform_schema`` and the stripped
  constraints are re-checked locally;
* client tools are ``strict`` and ``tool_choice`` stays ``auto`` (forcing a
  tool is rejected by current models); when streaming, each tool also sets
  ``eager_input_streaming`` and every parsed input is validated against its
  schema before it may run;
* the system prompt carries explicit cache breakpoints on its stable blocks,
  and multi-turn loops add top-level automatic caching for the growing tail;
* refusals: ``stop_reason == "refusal"`` is checked before content is read,
  and server-side fallbacks (``fallbacks: "default"``, beta
  ``server-side-fallback-2026-07-01``) are requested on the models that
  support them, unless ``TUIQIAO_FALLBACKS=off``;
* every request streams by default and is read with ``get_final_message()``.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from ..config import Settings, get_settings
from ..errors import LLMError, LLMOutputError, LLMRateLimited, LLMRefusal, LLMUnavailable
from . import models as M
from .base import check_structured, emit, validate_tool_call
from .schema import api_schema
from .types import (
    EventSink,
    FallbackSwitch,
    LLMRequest,
    LLMResult,
    StreamEvent,
    ToolCall,
    ToolSpec,
    Usage,
    text_of,
)

log = logging.getLogger("tuiqiao.llm.claude")

#: Explicit cache breakpoints allowed in one request (the API allows 4; the
#: automatic tail breakpoint of a multi-turn loop takes one of them).
MAX_BREAKPOINTS = 4
#: Above this, non-streaming requests trip the SDK's long-request guard.
NON_STREAMING_MAX_TOKENS = 16000
#: Retries of a turn whose streamed tool input the SDK could not parse at all.
MAX_JSON_RETRIES = 2
#: Retries of a truncated turn with a doubled ``max_tokens``.
MAX_TRUNCATION_RETRIES = 2

_OFFICIAL_ENDPOINTS = ("https://api.anthropic.com",)


class _UnparseableToolJSON(Exception):
    """The SDK raised ``ValueError`` while accumulating streamed tool input."""


def _sdk() -> Any:
    """The ``anthropic`` module, or ``None`` when the optional SDK is not installed."""
    try:
        import anthropic
    except ImportError:
        return None
    return anthropic


def echo_safe(content: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return content blocks in the form that may be sent back to the API.

    After a mid-output refusal fallback, the blocks *before the last*
    ``fallback`` block that came from the declining model must not be echoed:
    thinking, redacted thinking, client ``tool_use`` blocks, unpaired server
    tool calls and any unrecognised model-internal block.  Text blocks, paired
    server-tool blocks and the ``fallback`` blocks themselves stay exactly in
    place; everything after the last boundary is echoed unchanged.
    """
    last = -1
    for i, block in enumerate(content):
        if block.get("type") == "fallback":
            last = i
    if last < 0:
        return list(content)
    head = content[:last]
    result_ids = {b.get("tool_use_id") for b in head
                  if str(b.get("type", "")).endswith("_tool_result")}
    paired_ids = {b.get("id") for b in head
                  if b.get("type") == "server_tool_use" and b.get("id") in result_ids}
    kept: List[Dict[str, Any]] = []
    for block in head:
        kind = str(block.get("type", ""))
        if kind in ("text", "fallback") or (kind == "server_tool_use" and block.get("id") in paired_ids) or (kind.endswith("_tool_result") and block.get("tool_use_id") in paired_ids):
            kept.append(block)
    return kept + list(content[last:])


def _block_dict(block: Any) -> Dict[str, Any]:
    """An SDK content block as the dict the API sent (API field names, set fields only)."""
    if isinstance(block, dict):
        d = dict(block)
    else:
        d = block.to_dict(mode="json")
    d.pop("parsed_output", None)      # SDK-side convenience field, not an API field
    return d


class ClaudeLLM:
    name = "claude"

    def __init__(self, settings: Optional[Settings] = None, *, client: Any = None):
        self.settings = settings or get_settings()
        self._client = client
        self._lock = threading.Lock()
        self._schema_cache: Dict[str, Dict[str, Any]] = {}
        base_url = os.environ.get("ANTHROPIC_BASE_URL", "").strip().rstrip("/")
        #: Behind a proxy or gateway, fields the real API accepts may be rejected;
        #: beta features are then left off.
        self.custom_endpoint = bool(base_url) and base_url not in _OFFICIAL_ENDPOINTS

    # ── client ──────────────────────────────────────────────────────
    @property
    def client(self) -> Any:
        if self._client is None:
            with self._lock:
                if self._client is None:
                    self._client = self._make_client()
        return self._client

    def _make_client(self) -> Any:
        try:
            import anthropic
        except ImportError as exc:
            raise LLMUnavailable(
                "The Claude backend needs the Anthropic SDK: pip install 'cnpoetry-tuiqiao[claude]'"
            ) from exc
        try:
            return anthropic.Anthropic(max_retries=self.settings.llm_max_retries,
                                       timeout=self.settings.llm_timeout)
        except anthropic.AnthropicError as exc:
            raise LLMUnavailable(
                f"Could not create the Anthropic client: {exc}. "
                "Sign in with `ant auth login` or set ANTHROPIC_API_KEY.") from exc

    def describe(self) -> Dict[str, Any]:
        roles = {}
        for role, rc in sorted(self.settings.roles.items()):
            roles[role] = {"model": rc.model, "effort": rc.effort, "max_tokens": rc.max_tokens}
        sdk_module = _sdk()
        sdk = getattr(sdk_module, "__version__", "unknown") if sdk_module is not None else None
        return {
            "backend": self.name,
            "sdk_version": sdk,
            "roles": roles,
            "refusal_fallbacks": self._fallbacks_enabled(self.settings.default_model),
            "custom_endpoint": self.custom_endpoint,
        }

    # ── request construction ────────────────────────────────────────
    def _fallbacks_enabled(self, model: str) -> bool:
        return (self.settings.fallbacks == "default" and not self.custom_endpoint
                and M.supports_server_fallbacks(model))

    def _api_schema(self, schema: Dict[str, Any]) -> Dict[str, Any]:
        key = json.dumps(schema, sort_keys=True, ensure_ascii=False)
        cached = self._schema_cache.get(key)
        if cached is None:
            sdk = _sdk()
            transform = getattr(sdk, "transform_schema", None) if sdk is not None else None
            cached = transform(schema) if transform is not None else api_schema(schema)
            self._schema_cache[key] = cached
        return cached

    def _tool_param(self, spec: ToolSpec, eager: bool) -> Dict[str, Any]:
        param: Dict[str, Any] = {
            "name": spec.name,
            "description": spec.description,
            "input_schema": self._api_schema(spec.input_schema) if spec.strict else spec.input_schema,
        }
        if spec.strict:
            param["strict"] = True
        if eager:
            param["eager_input_streaming"] = True
        return param

    def build_params(self, req: LLMRequest) -> Tuple[Dict[str, Any], bool]:
        """Return ``(params, stream)`` for ``client.beta.messages``."""
        rc = self.settings.role(req.role)
        model = req.model or rc.model
        effort = req.effort or rc.effort
        max_tokens = max(1, min(M.MAX_OUTPUT_TOKENS, req.max_tokens or rc.max_tokens))
        stream = req.stream or max_tokens > NON_STREAMING_MAX_TOKENS
        params: Dict[str, Any] = {"model": model, "max_tokens": max_tokens,
                                  "messages": list(req.messages)}

        if req.system:
            slots = MAX_BREAKPOINTS - (1 if req.cache_conversation else 0)
            marked = [i for i, b in enumerate(req.system) if b.cache][-slots:] if slots > 0 else []
            blocks = []
            for i, b in enumerate(req.system):
                block: Dict[str, Any] = {"type": "text", "text": b.text}
                if i in marked:
                    block["cache_control"] = {"type": "ephemeral"}
                blocks.append(block)
            params["system"] = blocks

        output_config: Dict[str, Any] = {}
        if effort and M.supports_effort(model):
            output_config["effort"] = effort
        if req.schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": self._api_schema(req.schema)}
        if output_config:
            params["output_config"] = output_config

        if M.supports_adaptive_thinking(model):
            params["thinking"] = {"type": "adaptive"}

        if req.tools:
            eager = stream and not self.custom_endpoint
            params["tools"] = [self._tool_param(t, eager) for t in req.tools]
            params["tool_choice"] = {"type": "auto"}

        if req.cache_conversation:
            params["cache_control"] = {"type": "ephemeral"}

        if self._fallbacks_enabled(model):
            params["betas"] = [M.FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params, stream

    # ── the call ────────────────────────────────────────────────────
    def complete(self, req: LLMRequest, on_event: Optional[EventSink] = None) -> LLMResult:
        params, stream = self.build_params(req)
        requested = params["model"]
        effort = params.get("output_config", {}).get("effort", "")
        total = Usage()
        attempts = json_failures = truncations = 0
        started = time.monotonic()

        while True:
            attempts += 1
            try:
                message, raw_inputs = self._send(params, stream, req, on_event)
            except _UnparseableToolJSON as exc:
                json_failures += 1
                if json_failures > MAX_JSON_RETRIES:
                    raise LLMOutputError("the model's tool input could not be parsed as JSON",
                                         details={"role": req.role, "error": str(exc)[:500],
                                                  "usage": total, "model": requested,
                                                  "requested_model": requested}) from exc
                emit(on_event, StreamEvent("retry", req.role, req.label,
                                           data={"reason": "unparseable_tool_json"}))
                continue

            usage = self._usage(message)
            total.add(usage)
            content = [_block_dict(b) for b in message.content]
            served = str(message.model or requested)
            stop = str(message.stop_reason or "end_turn")

            if stop == "refusal":
                raise self._refusal(message, requested, total)

            safe = echo_safe(content)
            text = text_of(safe)
            calls = [ToolCall(id=str(b.get("id")), name=str(b.get("name")), input=b.get("input"))
                     for b in safe if b.get("type") == "tool_use"]
            truncated = stop == "max_tokens"
            needs_room = req.schema is not None or bool(calls) or not text.strip()
            if (truncated and needs_room and truncations < MAX_TRUNCATION_RETRIES
                    and params["max_tokens"] < M.MAX_OUTPUT_TOKENS):
                truncations += 1
                params["max_tokens"] = min(M.MAX_OUTPUT_TOKENS, params["max_tokens"] * 2)
                stream = stream or params["max_tokens"] > NON_STREAMING_MAX_TOKENS
                emit(on_event, StreamEvent("retry", req.role, req.label,
                                           data={"reason": "max_tokens",
                                                 "max_tokens": params["max_tokens"]}))
                continue

            for call in calls:
                if truncated:
                    # A truncated input usually still parses as a (partial) object: never run it.
                    call.invalid_reason = "tool input was cut off by max_tokens"
                    continue
                raw = raw_inputs.get(call.id)
                if raw is not None:
                    # The SDK's tolerant parser can silently drop malformed tails;
                    # the streamed fragments are re-parsed strictly.
                    try:
                        strict = json.loads(raw) if raw.strip() else {}
                    except ValueError:
                        call.invalid_reason = "tool input is not valid JSON"
                        call.raw = raw
                        continue
                    call.input = strict
                call.invalid_reason = validate_tool_call(req, call)

            data: Any = None
            schema_errors: List[str] = []
            if req.schema is not None:
                if truncated or stop == "model_context_window_exceeded":
                    raise LLMOutputError("the structured answer was cut off",
                                         details={"role": req.role, "stop_reason": stop,
                                                  "usage": total, "model": served,
                                                  "requested_model": requested})
                try:
                    data = json.loads(text)
                except ValueError as exc:
                    json_failures += 1
                    if json_failures <= MAX_JSON_RETRIES:
                        emit(on_event, StreamEvent("retry", req.role, req.label,
                                                   data={"reason": "invalid_structured_json"}))
                        continue
                    raise LLMOutputError("the structured answer is not valid JSON",
                                         details={"role": req.role, "text": text[:500],
                                                  "usage": total, "model": served,
                                                  "requested_model": requested}) from exc
                schema_errors = check_structured(req, data)

            switches, by_fallback = self._fallback_info(message, content)
            return LLMResult(
                role=req.role, backend=self.name, model=served, requested_model=requested,
                text=text, data=data, schema_errors=schema_errors, tool_calls=calls,
                stop_reason=stop, content=safe, usage=total, switches=switches,
                served_by_fallback=by_fallback, effort=effort,
                latency_ms=(time.monotonic() - started) * 1000, attempts=attempts,
                label=req.label,
            )

    def _send(self, params: Dict[str, Any], stream: bool, req: LLMRequest,
              on_event: Optional[EventSink]) -> Tuple[Any, Dict[str, str]]:
        """Run one request; return the final message and the raw streamed tool inputs by id."""
        sdk = _sdk()
        api = self.client.beta.messages
        try:
            if not stream:
                return api.create(**params), {}
            fragments: Dict[int, List[str]] = {}
            with api.stream(**params) as s:
                try:
                    for event in s:
                        if (getattr(event, "type", "") == "content_block_delta"
                                and getattr(event.delta, "type", "") == "input_json_delta"):
                            fragments.setdefault(event.index, []).append(event.delta.partial_json)
                        self._relay(event, req, on_event)
                    final = s.get_final_message()
                except ValueError as exc:
                    # Raised by the SDK for streamed tool JSON it cannot parse at all
                    # (event sinks are shielded by ``emit`` and cannot raise here).
                    raise _UnparseableToolJSON(str(exc)) from exc
            raw_inputs = {}
            for index, parts in fragments.items():
                if index < len(final.content) and getattr(final.content[index], "type", "") == "tool_use":
                    raw_inputs[str(final.content[index].id)] = "".join(parts)
            return final, raw_inputs
        except _UnparseableToolJSON:
            raise
        except Exception as exc:
            if sdk is not None and isinstance(exc, sdk.APIError):
                raise self._map_error(exc, str(params.get("model", ""))) from exc
            if sdk is not None and isinstance(exc, sdk.AnthropicError):
                raise LLMUnavailable(f"Anthropic SDK error: {exc}") from exc
            raise

    def _relay(self, event: Any, req: LLMRequest, on_event: Optional[EventSink]) -> None:
        if on_event is None:
            return
        kind = getattr(event, "type", "")
        if kind == "text":
            emit(on_event, StreamEvent("text", req.role, req.label, text=event.text))
        elif kind == "input_json":
            emit(on_event, StreamEvent("tool_input", req.role, req.label, text=event.partial_json))
        elif kind == "message_start":
            emit(on_event, StreamEvent("start", req.role, req.label,
                                       data={"model": str(event.message.model)}))
        elif kind == "content_block_start":
            block = event.content_block
            btype = getattr(block, "type", "")
            if btype == "thinking":
                emit(on_event, StreamEvent("thinking", req.role, req.label))
            elif btype == "tool_use":
                emit(on_event, StreamEvent("tool_use", req.role, req.label,
                                           data={"id": block.id, "name": block.name}))
            elif btype == "fallback":
                emit(on_event, StreamEvent("fallback", req.role, req.label,
                                           data={"from": str(block.from_.model),
                                                 "to": str(block.to.model)}))

    # ── response interpretation ─────────────────────────────────────
    @staticmethod
    def _usage(message: Any) -> Usage:
        u = message.usage
        served = str(message.model)
        iterations = list(getattr(u, "iterations", None) or [])
        parts: List[Tuple[str, int, int, int, int]] = []
        if iterations:
            for it in iterations:
                parts.append((str(getattr(it, "model", None) or served),
                              int(getattr(it, "input_tokens", 0) or 0),
                              int(getattr(it, "output_tokens", 0) or 0),
                              int(getattr(it, "cache_read_input_tokens", 0) or 0),
                              int(getattr(it, "cache_creation_input_tokens", 0) or 0)))
        else:
            parts.append((served, int(u.input_tokens or 0), int(u.output_tokens or 0),
                          int(getattr(u, "cache_read_input_tokens", 0) or 0),
                          int(getattr(u, "cache_creation_input_tokens", 0) or 0)))
        usage = Usage(calls=1)
        for model, inp, out, cr, cw in parts:
            cost, exact = M.cost_usd(model, input_tokens=inp, output_tokens=out,
                                     cache_read=cr, cache_write=cw)
            usage.input_tokens += inp
            usage.output_tokens += out
            usage.cache_read_input_tokens += cr
            usage.cache_creation_input_tokens += cw
            usage.cost_usd += cost
            usage.cost_exact = usage.cost_exact and exact
        return usage

    @staticmethod
    def _fallback_info(message: Any, content: List[Dict[str, Any]]) -> Tuple[List[FallbackSwitch], bool]:
        switches = [FallbackSwitch(str((b.get("from") or {}).get("model", "")),
                                   str((b.get("to") or {}).get("model", "")))
                    for b in content if b.get("type") == "fallback"]
        iterations = getattr(message.usage, "iterations", None) or []
        served_by_fallback = any(getattr(it, "type", "") == "fallback_message" for it in iterations)
        return switches, served_by_fallback

    @staticmethod
    def _refusal(message: Any, requested: str, usage: Usage) -> LLMRefusal:
        sd = getattr(message, "stop_details", None)
        category = getattr(sd, "category", None) if sd is not None else None
        explanation = getattr(sd, "explanation", None) if sd is not None else None
        recommended = getattr(sd, "recommended_model", None) if sd is not None else None
        text = "the model declined this request"
        if category:
            text += f" (category: {category})"
        details: Dict[str, Any] = {"category": category, "explanation": explanation,
                                   "recommended_model": recommended,
                                   "model": str(message.model), "requested_model": requested,
                                   "stop_reason": "refusal", "usage": usage}
        return LLMRefusal(text, details=details)

    @staticmethod
    def _map_error(exc: Any, model: str) -> LLMError:
        anthropic = _sdk()
        status = getattr(exc, "status_code", None)
        detail = getattr(exc, "message", None) or str(exc)
        details = {"status": status, "request_id": getattr(exc, "request_id", None),
                   "model": model, "api_message": str(detail)[:500]}
        if isinstance(exc, anthropic.AuthenticationError):
            return LLMUnavailable("Anthropic rejected the credentials (401). "
                                  "Sign in with `ant auth login` or set ANTHROPIC_API_KEY.",
                                  details=details)
        if isinstance(exc, anthropic.PermissionDeniedError):
            return LLMUnavailable(f"this account may not use {model} (403)", details=details)
        if isinstance(exc, anthropic.NotFoundError):
            return LLMUnavailable(f"model or endpoint not found (404): {model}", details=details)
        if isinstance(exc, anthropic.RateLimitError):
            return LLMRateLimited("rate limited (429) after automatic retries", details=details)
        if isinstance(exc, anthropic.BadRequestError):
            return LLMError(f"the API rejected the request (400): {detail}", details=details)
        if isinstance(exc, anthropic.APITimeoutError):
            return LLMUnavailable("the request to the Anthropic API timed out", details=details)
        if isinstance(exc, anthropic.APIConnectionError):
            return LLMUnavailable("could not reach the Anthropic API", details=details)
        if status == 529:
            return LLMRateLimited("the API is overloaded (529) after automatic retries",
                                  details=details)
        return LLMError(f"Anthropic API error {status}: {detail}", details=details)
