"""MCP (stdio JSON-RPC) and HTTP front-ends, exercised in-process."""
from __future__ import annotations

import dataclasses
import io
import json
import threading
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

import pytest

from tuiqiao.agent import ToolContext
from tuiqiao.config import get_settings
from tuiqiao.server.http import make_server
from tuiqiao.server.mcp import LATEST, MCPServer


# ── MCP ──────────────────────────────────────────────────────────────
def _mcp(lib, local_llm, *messages: Any) -> List[Dict[str, Any]]:
    out = io.StringIO()
    server = MCPServer(ToolContext(lib=lib, llm=local_llm), out)
    lines = [m if isinstance(m, str) else json.dumps(m, ensure_ascii=False) for m in messages]
    server.serve(io.StringIO("\n".join(lines) + "\n"))
    return [json.loads(line) for line in out.getvalue().splitlines()]


def _rpc(mid: int, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}


def test_mcp_handshake_and_listing(lib, local_llm):
    replies = _mcp(lib, local_llm,
                   _rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                          "clientInfo": {"name": "test", "version": "0"}}),
                   {"jsonrpc": "2.0", "method": "notifications/initialized"},
                   _rpc(2, "tools/list"), _rpc(3, "resources/list"), _rpc(4, "prompts/list"), _rpc(5, "ping"))
    by_id = {r["id"]: r for r in replies}
    assert len(replies) == 5                                   # the notification is not answered
    init = by_id[1]["result"]
    assert init["protocolVersion"] == "2025-06-18" and init["serverInfo"]["name"] == "tuiqiao"
    tools = by_id[2]["result"]["tools"]
    assert len(tools) == 13
    compose = next(t for t in tools if t["name"] == "compose_poem")
    assert compose["inputSchema"]["type"] == "object" and compose["annotations"]["readOnlyHint"] is False
    uris = [r["uri"] for r in by_id[3]["result"]["resources"]]
    assert "tuiqiao://forms" in uris and sum(u.startswith("tuiqiao://moods/") for u in uris) == 24
    assert {p["name"] for p in by_id[4]["result"]["prompts"]} >= {"compose", "critique"}
    assert by_id[5]["result"] == {}


def test_mcp_unknown_version_falls_back_to_latest(lib, local_llm):
    (reply,) = _mcp(lib, local_llm, _rpc(1, "initialize", {"protocolVersion": "1999-01-01"}))
    assert reply["result"]["protocolVersion"] == LATEST


def test_mcp_tool_calls(lib, local_llm):
    replies = _mcp(lib, local_llm,
                   _rpc(1, "initialize", {"protocolVersion": "2025-06-18"}),
                   _rpc(2, "tools/call", {"name": "tone_lookup", "arguments": {"text": "风急天高"}}),
                   _rpc(3, "tools/call", {"name": "tone_lookup", "arguments": {"bad": 1}}),
                   _rpc(4, "tools/call", {"name": "compose_poem", "arguments": {"prompt": "五绝，秋夜"},
                                          "_meta": {"progressToken": "p1"}}))
    by_id = {r["id"]: r for r in replies if "id" in r}
    ok = by_id[2]["result"]
    assert not ok["isError"] and ok["structuredContent"]["lines"][0]["pattern"] == "平仄平平"
    assert json.loads(ok["content"][0]["text"])["ok"] is True
    assert by_id[3]["result"]["isError"]
    assert "poem" in by_id[4]["result"]["structuredContent"]
    progress = [r for r in replies if r.get("method") == "notifications/progress"]
    assert progress and all(p["params"]["progressToken"] == "p1" for p in progress)
    values = [p["params"]["progress"] for p in progress]
    assert values == sorted(values)


def test_mcp_resources_and_errors(lib, local_llm):
    replies = _mcp(lib, local_llm,
                   _rpc(1, "resources/read", {"uri": "tuiqiao://moods/chongdan"}),
                   _rpc(2, "resources/read", {"uri": "tuiqiao://nope"}),
                   _rpc(3, "no/such/method"),
                   "{not json",
                   _rpc(4, "prompts/get", {"name": "compose", "arguments": {"request": "写春雨"}}))
    by_id = {r.get("id"): r for r in replies}
    text = by_id[1]["result"]["contents"][0]["text"]
    assert "冲淡" in text
    assert by_id[2]["error"]["code"] == -32002
    assert by_id[3]["error"]["code"] == -32601
    assert by_id[None]["error"]["code"] == -32700
    assert by_id[4]["result"]["messages"][0]["role"] == "user"


# ── HTTP ─────────────────────────────────────────────────────────────
class _Client:
    def __init__(self, base: str, token: str = ""):
        self.base, self.token = base, token

    def call(self, method: str, path: str, body: Any = None, raw: Optional[bytes] = None,
             headers: Optional[Dict[str, str]] = None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()


def _serve(settings=None):
    server = make_server("127.0.0.1", 0, settings=settings, backend="local")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture(scope="module")
def http(lib):
    server, base = _serve()
    yield _Client(base)
    server.shutdown()
    server.server_close()


def test_studio_assets_are_served_under_a_strict_policy(http):
    status, headers, body = http.call("GET", "/")
    page = body.decode("utf-8")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    csp = headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp and "frame-ancestors 'none'" in csp
    # the policy forbids inline code, so the page must carry none
    assert '<script src="/static/app.js" defer></script>' in page
    assert "<script>" not in page and "style=" not in page and "<style" not in page and " on" + "click=" not in page
    for path, ctype in (("/static/app.js", "text/javascript"), ("/static/app.css", "text/css"),
                        ("/static/seal.svg", "image/svg+xml")):
        status, headers, body = http.call("GET", path)
        assert status == 200 and headers["Content-Type"].startswith(ctype) and body, path
        assert headers["Content-Security-Policy"] == csp and headers["X-Content-Type-Options"] == "nosniff"
    script = http.call("GET", "/static/app.js")[2].decode("utf-8")
    assert ".innerHTML" not in script and "eval(" not in script         # server text is rendered as text only
    for path in ("/static/../config.py", "/static/%2e%2e/http.py", "/static/missing.js"):
        assert http.call("GET", path)[0] == 404, path


def test_http_health_and_catalogues(http):
    status, headers, body = http.call("GET", "/api/health")
    data = json.loads(body)
    assert status == 200 and data["status"] == "ok" and data["backend"] == "local"
    assert data["corpus"]["ready"] and data["auth"] is False
    assert headers["X-Content-Type-Options"] == "nosniff"
    status, _, body = http.call("GET", "/api/moods")
    assert status == 200 and len(json.loads(body)["moods"]) == 24
    status, headers, body = http.call("GET", "/")
    assert status == 200 and "script-src 'self'" in headers["Content-Security-Policy"]
    status, _, _ = http.call("GET", "/../../etc/passwd")
    assert status == 404


def test_http_verify_and_tools(http):
    status, _, body = http.call("POST", "/api/verify", {"text": "白日依山尽，黄河入海流。欲穷千里目，更上一层楼。"})
    verdict = json.loads(body)
    assert status == 200 and verdict["ok"] and verdict["passed"]
    assert len(verdict["grid"]) == 4 and verdict["grid"][0][1]["char"] == "日"     # the studio's tone grid
    status, _, body = http.call("POST", "/api/verify", {"text": "春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少。",
                                                       "form": "五绝"})
    verdict = json.loads(body)
    assert status == 200 and verdict["ok"] and not verdict["passed"] and verdict["counts"]["error"] > 0
    status, _, body = http.call("POST", "/api/tools/tone_lookup", {"text": "风"})
    assert status == 200 and json.loads(body)["ok"]
    status, _, _ = http.call("POST", "/api/tools/nope", {})
    assert status == 404
    status, _, body = http.call("POST", "/api/compose", {"prompt": "五绝", "bogus": 1})
    assert status == 400 and json.loads(body)["error"]["code"]
    status, _, _ = http.call("POST", "/api/verify", raw=b"{not json")
    assert status == 400


def test_http_compose_json_and_stream(http):
    status, _, body = http.call("POST", "/api/compose", {"prompt": "七绝，春雨", "seed": 2})
    result = json.loads(body)
    assert status == 200 and result["report"]["ok"] and result["poem"]["form_id"] == "七绝"
    status, headers, body = http.call("POST", "/api/compose", {"prompt": "七绝，春雨", "seed": 2},
                                      headers={"Accept": "text/event-stream"})
    assert status == 200 and headers["Content-Type"].startswith("text/event-stream")
    events = [line[len("event: "):] for line in body.decode().splitlines() if line.startswith("event: ")]
    assert events[0] == "run" and events[-1] == "done"
    assert {"stage", "version", "result"} <= set(events)


def test_http_chat_history(http):
    status, _, body = http.call("POST", "/api/chat", {"message": "什么是冲淡"})
    first = json.loads(body)
    assert status == 200 and first["tools"][0]["name"] == "describe_mood"
    status, _, body = http.call("POST", "/api/chat", {"message": "「风」字平仄", "history": first["messages"]})
    assert status == 200 and json.loads(body)["tools"][0]["name"] == "tone_lookup"


def test_http_token_auth(lib):
    settings = dataclasses.replace(get_settings(), server_token="s3cret")
    server, base = _serve(settings)
    try:
        assert _Client(base).call("GET", "/api/health")[0] == 200          # health stays open
        assert _Client(base).call("GET", "/api/moods")[0] == 401
        assert _Client(base, "wrong").call("GET", "/api/moods")[0] == 401
        assert _Client(base, "s3cret").call("GET", "/api/moods")[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_http_refuses_public_bind_without_token():
    from tuiqiao.errors import InvalidRequest
    settings = dataclasses.replace(get_settings(), server_token="")
    with pytest.raises(InvalidRequest):
        make_server("0.0.0.0", 0, settings=settings, backend="local")
