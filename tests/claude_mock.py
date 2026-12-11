"""A recording mock of the Messages API for offline tests of the Claude backend.

The real Anthropic SDK is used end to end; only the HTTP transport is
replaced.  Request bodies and headers are recorded, and responses are served
either as JSON or as a server-sent-event stream generated from the final
content blocks, so the SDK's own stream accumulator is exercised.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

try:  # the SDK is an optional extra
    import anthropic
    import httpx2
except ImportError:  # pragma: no cover - tests are skipped without the SDK
    anthropic = None
    httpx2 = None

HAVE_SDK = anthropic is not None and httpx2 is not None


def message(content: List[Dict[str, Any]], *, stop_reason: str = "end_turn",
            model: str = "claude-opus-5-5", usage: Optional[Dict[str, Any]] = None,
            stop_details: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {
        "id": "msg_test", "type": "message", "role": "assistant", "model": model,
        "content": content, "stop_reason": stop_reason, "stop_sequence": None,
        "stop_details": stop_details,
        "usage": usage or {"input_tokens": 120, "output_tokens": 40,
                           "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
    }


def _sse(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def sse_stream(msg: Dict[str, Any], *, chunk: int = 7) -> bytes:
    """Serialise a final message as the event stream the API would have sent."""
    start = dict(msg, content=[], stop_reason=None, stop_details=None,
                 usage=dict(msg["usage"], output_tokens=1))
    start["usage"].pop("iterations", None)
    out = [_sse("message_start", {"type": "message_start", "message": start})]
    for i, block in enumerate(msg["content"]):
        kind = block["type"]
        if kind == "text":
            out.append(_sse("content_block_start", {"type": "content_block_start", "index": i,
                                                    "content_block": {"type": "text", "text": ""}}))
            text = block["text"]
            for j in range(0, len(text), chunk):
                out.append(_sse("content_block_delta", {
                    "type": "content_block_delta", "index": i,
                    "delta": {"type": "text_delta", "text": text[j:j + chunk]}}))
        elif kind == "thinking":
            out.append(_sse("content_block_start", {
                "type": "content_block_start", "index": i,
                "content_block": {"type": "thinking", "thinking": "", "signature": ""}}))
            out.append(_sse("content_block_delta", {
                "type": "content_block_delta", "index": i,
                "delta": {"type": "signature_delta", "signature": block.get("signature", "sig")}}))
        elif kind == "tool_use":
            out.append(_sse("content_block_start", {
                "type": "content_block_start", "index": i,
                "content_block": {"type": "tool_use", "id": block["id"], "name": block["name"],
                                  "input": {}}}))
            raw = block.get("_raw_json") or json.dumps(block["input"], ensure_ascii=False)
            for j in range(0, len(raw), chunk):
                out.append(_sse("content_block_delta", {
                    "type": "content_block_delta", "index": i,
                    "delta": {"type": "input_json_delta", "partial_json": raw[j:j + chunk]}}))
        else:  # fallback blocks and anything else arrive whole
            out.append(_sse("content_block_start", {"type": "content_block_start", "index": i,
                                                    "content_block": block}))
        out.append(_sse("content_block_stop", {"type": "content_block_stop", "index": i}))
    out.append(_sse("message_delta", {
        "type": "message_delta",
        "delta": {"stop_reason": msg["stop_reason"], "stop_sequence": None,
                  "stop_details": msg.get("stop_details")},
        "usage": msg["usage"]}))
    out.append(_sse("message_stop", {"type": "message_stop"}))
    return "".join(out).encode("utf-8")


class MockAPI:
    """Serve queued messages and record every request."""

    def __init__(self, *responses: Any):
        self.responses: List[Any] = list(responses)
        self.requests: List[Dict[str, Any]] = []
        self.headers: List[Dict[str, str]] = []

    def __call__(self, request: Any) -> Any:
        body = json.loads(request.content.decode("utf-8"))
        self.requests.append(body)
        self.headers.append({k.lower(): v for k, v in request.headers.items()})
        if not self.responses:
            return httpx2.Response(500, json={"type": "error", "error": {
                "type": "api_error", "message": "mock has no response left"}})
        item = self.responses.pop(0)
        if callable(item):
            item = item(body)
        if isinstance(item, tuple):          # (status, error-json)
            status, payload = item
            return httpx2.Response(status, json=payload)
        if body.get("stream"):
            return httpx2.Response(200, content=sse_stream(item),
                                   headers={"content-type": "text/event-stream"})
        return httpx2.Response(200, json=item)

    def client(self, *, max_retries: int = 0) -> Any:
        return anthropic.Anthropic(
            api_key="sk-ant-test", base_url="https://api.anthropic.com", max_retries=max_retries,
            http_client=httpx2.Client(transport=httpx2.MockTransport(self)))


def error(status: int, kind: str, text: str) -> tuple:
    return status, {"type": "error", "error": {"type": kind, "message": text}}


Responder = Callable[[Dict[str, Any]], Dict[str, Any]]
