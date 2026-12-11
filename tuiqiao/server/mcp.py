"""Model Context Protocol server over stdio (JSON-RPC 2.0, one message per line).

Exposes the Tuiqiao tools (``tools/list``, ``tools/call``), the mood atlas and
form catalogue as resources, and two prompt templates.  Register it with an MCP
client as the command ``tuiqiao mcp``.  ``compose_poem`` reports progress
when the client sends a progress token.  Only protocol messages go to stdout;
everything else (warnings, library output) goes to stderr.
"""
from __future__ import annotations

import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import IO, Any, Dict, List, Optional

from .._version import __version__
from ..agent.tools import TOOLS, ToolContext, call_tool

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
LATEST = SUPPORTED_VERSIONS[0]

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603

INSTRUCTIONS = (
    "Tuiqiao (推敲) composes and checks Chinese poetry against the CNPoetry-Hermes corpus. "
    "Use compose_poem to write a poem (it verifies tones, rhyme and originality itself); "
    "verify_poem to check one; describe_mood, find_exemplars, search_poems and get_poem for "
    "background; tone_lookup, rhyme_lookup, form_info and suggest_characters for prosody questions. "
    "Quote classical lines only as the tools return them, with their citations.")

_STAGES = ("brief", "research", "conceive", "draft", "critic", "polish")


class MCPServer:
    def __init__(self, ctx: Optional[ToolContext] = None, out: Optional[IO[str]] = None):
        self.ctx = ctx or ToolContext()
        self.out = out or sys.stdout
        self._write_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tuiqiao-mcp")
        self.initialized = False
        self.version = LATEST

    # ── transport ────────────────────────────────────────────────────
    def send(self, message: Dict[str, Any]) -> None:
        line = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
        with self._write_lock:
            self.out.write(line + "\n")
            self.out.flush()

    def serve(self, stream: IO[str]) -> None:
        for raw in stream:
            raw = raw.strip()
            if raw:
                self.handle_line(raw)
        self._pool.shutdown(wait=True)

    def handle_line(self, raw: str) -> None:
        try:
            message = json.loads(raw)
        except ValueError:
            self.send(_error(None, PARSE_ERROR, "Parse error"))
            return
        for m in message if isinstance(message, list) else [message]:
            self.dispatch(m)

    # ── dispatch ─────────────────────────────────────────────────────
    def dispatch(self, m: Any) -> None:
        if not isinstance(m, dict) or m.get("jsonrpc") != "2.0" or not isinstance(m.get("method", ""), str):
            if isinstance(m, dict) and ("result" in m or "error" in m):
                return                      # a response to a request we never send
            self.send(_error(m.get("id") if isinstance(m, dict) else None, INVALID_REQUEST, "Invalid Request"))
            return
        method, mid, params = m.get("method", ""), m.get("id"), m.get("params") or {}
        if mid is None:                      # notification: never answered
            if method == "notifications/initialized":
                self.initialized = True
            return
        if method == "tools/call":
            self._pool.submit(self._call_tool, mid, params)
            return
        try:
            result = self._handle(method, params)
        except _RPCError as exc:
            self.send(_error(mid, exc.code, exc.message, exc.data))
            return
        except Exception as exc:
            self.send(_error(mid, INTERNAL_ERROR, f"{type(exc).__name__}: {exc}"))
            return
        self.send({"jsonrpc": "2.0", "id": mid, "result": result})

    def _handle(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if method == "initialize":
            requested = str(params.get("protocolVersion", ""))
            self.version = requested if requested in SUPPORTED_VERSIONS else LATEST
            return {"protocolVersion": self.version,
                    "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False},
                                     "prompts": {"listChanged": False}, "logging": {}},
                    "serverInfo": {"name": "tuiqiao", "title": "推敲 Tuiqiao", "version": __version__},
                    "instructions": INSTRUCTIONS}
        if method == "ping":
            return {}
        if method == "logging/setLevel":
            return {}
        if method == "tools/list":
            return {"tools": [self._tool_entry(t) for t in TOOLS.values()]}
        if method == "resources/list":
            return {"resources": self._resources()}
        if method == "resources/templates/list":
            return {"resourceTemplates": [
                {"uriTemplate": "tuiqiao://moods/{mood}", "name": "mood", "title": "A mood of the atlas",
                 "mimeType": "application/json"},
                {"uriTemplate": "tuiqiao://forms/{form}", "name": "form", "title": "A form or ci tune",
                 "mimeType": "application/json"}]}
        if method == "resources/read":
            return self._read_resource(str(params.get("uri", "")))
        if method == "prompts/list":
            return {"prompts": PROMPTS}
        if method == "prompts/get":
            return self._prompt(str(params.get("name", "")), params.get("arguments") or {})
        raise _RPCError(METHOD_NOT_FOUND, f"Method not found: {method}")

    # ── tools ────────────────────────────────────────────────────────
    @staticmethod
    def _tool_entry(tool) -> Dict[str, Any]:
        return {"name": tool.name, "title": tool.title, "description": tool.description,
                "inputSchema": tool.input_schema,
                "annotations": {"title": tool.title, "readOnlyHint": tool.read_only,
                                "destructiveHint": False, "idempotentHint": tool.read_only,
                                "openWorldHint": not tool.read_only}}

    def _call_tool(self, mid: Any, params: Dict[str, Any]) -> None:
        name = params.get("name")
        if not isinstance(name, str) or name not in TOOLS:
            self.send(_error(mid, INVALID_PARAMS, f"Unknown tool: {name}"))
            return
        token = (params.get("_meta") or {}).get("progressToken")
        ctx = self.ctx
        if token is not None and name == "compose_poem":
            ctx = ToolContext(lib=self.ctx.lib, llm=self.ctx.llm, budget_usd=self.ctx.budget_usd,
                              on_event=self._progress(token))
        try:
            outcome = call_tool(name, params.get("arguments") or {}, ctx)
        except Exception as exc:
            outcome_dict = {"ok": False, "error": {"code": "TOOL_FAILED", "message": str(exc)}}
            self.send({"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": json.dumps(outcome_dict, ensure_ascii=False)}],
                "isError": True}})
            return
        payload = outcome.to_dict()
        result: Dict[str, Any] = {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                                  "isError": not outcome.ok}
        if self.version >= "2025-06-18":
            result["structuredContent"] = payload
        self.send({"jsonrpc": "2.0", "id": mid, "result": result})

    def _progress(self, token: Any):
        def on_event(ev: Dict[str, Any]) -> None:
            if ev.get("type") == "stage" and ev.get("status") == "done" and ev.get("stage") in _STAGES:
                self.send({"jsonrpc": "2.0", "method": "notifications/progress",
                           "params": {"progressToken": token, "progress": _STAGES.index(ev["stage"]) + 1,
                                      "total": len(_STAGES), "message": f"{ev['stage']} done"}})
        return on_event

    # ── resources and prompts ────────────────────────────────────────
    def _resources(self) -> List[Dict[str, Any]]:
        atlas = self.ctx.lib.atlas
        out = [{"uri": "tuiqiao://forms", "name": "forms", "title": "Form catalogue",
                "description": "近体, 古风, 对联, 现代诗 and every ci tune", "mimeType": "application/json"}]
        out += [{"uri": f"tuiqiao://moods/{m.id}", "name": m.id, "title": f"{m.name} · {m.en}",
                 "description": m.gist, "mimeType": "application/json"} for m in atlas.all()]
        return out

    def _read_resource(self, uri: str) -> Dict[str, Any]:
        if uri == "tuiqiao://forms":
            outcome = call_tool("form_info", {}, self.ctx)
        elif uri.startswith("tuiqiao://moods/"):
            outcome = call_tool("describe_mood", {"mood": uri.rsplit("/", 1)[1]}, self.ctx)
        elif uri.startswith("tuiqiao://forms/"):
            outcome = call_tool("form_info", {"form": uri.rsplit("/", 1)[1]}, self.ctx)
        else:
            raise _RPCError(-32002, f"Resource not found: {uri}")
        if not outcome.ok:
            raise _RPCError(-32002, f"Resource not found: {uri}", outcome.error)
        return {"contents": [{"uri": uri, "mimeType": "application/json",
                              "text": json.dumps(outcome.data, ensure_ascii=False)}]}

    def _prompt(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "compose":
            text = (f"请用 compose_poem 创作：{args.get('request', '')}。"
                    "完成后给出作品、校验结论与创作声明，并用一两句话说明立意。")
        elif name == "critique":
            text = (f"请用 verify_poem 校验下面这首诗，再用 analyze_mood 看它的意境，然后以《人间词话》的眼光"
                    f"给出评语与最值得做的一处修改（修改后再次校验）：\n{args.get('poem', '')}")
        else:
            raise _RPCError(INVALID_PARAMS, f"Unknown prompt: {name}")
        return {"description": next(p["description"] for p in PROMPTS if p["name"] == name),
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}


PROMPTS = [
    {"name": "compose", "title": "Compose a poem", "description": "Compose a verified poem from a request.",
     "arguments": [{"name": "request", "description": "What to write, e.g. 秋夜怀友的七绝，空灵", "required": True}]},
    {"name": "critique", "title": "Critique a poem", "description": "Verify and critique a poem, then revise it.",
     "arguments": [{"name": "poem", "description": "The poem to critique", "required": True}]},
]


class _RPCError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


def _error(mid: Any, code: int, message: str, data: Any = None) -> Dict[str, Any]:
    err: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": mid, "error": err}


def main() -> int:
    """Run the server on stdin/stdout; anything else written to stdout is diverted to stderr."""
    protocol_out = sys.stdout
    sys.stdout = sys.stderr
    try:
        server = MCPServer(out=protocol_out)
        server.serve(sys.stdin)
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout = protocol_out
    return 0


__all__ = ["LATEST", "SUPPORTED_VERSIONS", "MCPServer", "main"]
