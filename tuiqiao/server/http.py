"""HTTP API and studio UI (standard library only).

    GET  /                      the studio (static single-page app)
    GET  /api/health            status, backend, corpus
    GET  /api/moods | /api/forms | /api/tools
    POST /api/compose           CompositionRequest JSON → result; ``?stream=1`` → server-sent events
    POST /api/chat              {"message", "history"} → agent reply; ``?stream=1`` → events
    POST /api/verify            verify_poem arguments → verification
    POST /api/tools/{name}      any tool

The server binds to 127.0.0.1 by default.  With ``TUIQIAO_SERVER_TOKEN`` set,
every /api/ call except health needs ``Authorization: Bearer <token>``;
binding to any other address requires a token.  Long-running calls are
limited to a few at a time and each streams progress so a client can show it.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import mimetypes
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .._version import __version__
from ..agent import PoetAgent, ToolContext, call_tool
from ..agent.tools import TOOLS
from ..compose import Composer, CompositionRequest
from ..config import Settings, get_settings
from ..errors import (
    BudgetExceeded,
    InvalidRequest,
    KnowledgeBaseUnavailable,
    LLMError,
    LLMRateLimited,
    LLMRefusal,
    LLMUnavailable,
    TuiqiaoError,
)
from ..llm import get_llm
from ..retrieval.library import get_library

STATIC = Path(__file__).with_name("static")
MAX_BODY = 256 * 1024
KEEPALIVE_S = 15.0
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def status_for(exc: BaseException) -> int:
    if isinstance(exc, (InvalidRequest, ValueError)):
        return 400
    if isinstance(exc, BudgetExceeded):
        return 402
    if isinstance(exc, LLMRefusal):
        return 422
    if isinstance(exc, LLMRateLimited):
        return 429
    if isinstance(exc, (LLMUnavailable, KnowledgeBaseUnavailable)):
        return 503
    if isinstance(exc, LLMError):
        return 502
    return 500


def error_body(exc: BaseException) -> Dict[str, Any]:
    if isinstance(exc, TuiqiaoError):
        return {"error": exc.to_dict()}
    if isinstance(exc, ValueError):
        return {"error": {"code": "INVALID_REQUEST", "message": str(exc)}}
    return {"error": {"code": "INTERNAL_ERROR", "message": "internal error"}}


class App:
    """Shared state of the server: one library, backend, composer and agent."""

    def __init__(self, settings: Optional[Settings] = None, backend: Optional[str] = None,
                 max_concurrent: int = 4):
        self.settings = settings or get_settings()
        self.lib = get_library()
        self.llm = get_llm(backend, self.settings)
        self.composer = Composer(self.lib, self.llm, self.settings)
        self.agent = PoetAgent(self.lib, self.llm, self.settings)
        self.ctx = ToolContext(lib=self.lib, llm=self.llm, detail=True)
        self.slots = threading.BoundedSemaphore(max_concurrent)
        self.started = time.time()

    def health(self) -> Dict[str, Any]:
        kb = self.lib.kb
        return {"status": "ok", "version": __version__, "backend": self.llm.name,
                "llm": self.llm.describe(), "uptime_s": round(time.time() - self.started, 1),
                "corpus": {"name": "CNPoetry-Hermes", "version": kb.version, "ready": kb.ready,
                           "poems": len(kb.poems) if kb.ready else 0},
                "tools": sorted(TOOLS), "auth": bool(self.settings.server_token)}


class Handler(BaseHTTPRequestHandler):
    server_version = f"Tuiqiao/{__version__}"
    app: App                      # set on the subclass made by make_server
    protocol_version = "HTTP/1.1"

    # ── plumbing ─────────────────────────────────────────────────────
    def log_message(self, fmt: str, *args: Any) -> None:     # quieter, single-line logs
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    def _headers(self, status: int, ctype: str, length: Optional[int] = None, extra: Optional[Dict] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _json(self, status: int, body: Any) -> None:
        data = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(data))
        self.wfile.write(data)

    def _body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise InvalidRequest(f"request body too large ({length} bytes; at most {MAX_BODY})")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError) as exc:
            raise InvalidRequest("the body is not valid JSON") from exc
        if not isinstance(data, dict):
            raise InvalidRequest("the body must be a JSON object")
        return data

    def _authorised(self) -> bool:
        token = self.app.settings.server_token
        if not token:
            return True
        got = self.headers.get("Authorization", "")
        return got.startswith("Bearer ") and hmac.compare_digest(got[7:].strip().encode(), token.encode())

    # ── routes ───────────────────────────────────────────────────────
    def do_GET(self) -> None:
        url = urlparse(self.path)
        path = url.path
        try:
            if path == "/api/health":
                return self._json(200, self.app.health())
            if path.startswith("/api/"):
                if not self._authorised():
                    return self._json(401, {"error": {"code": "UNAUTHORIZED", "message": "missing or wrong token"}})
                if path == "/api/moods":
                    return self._json(200, call_tool("describe_mood", {}, self.app.ctx).to_dict())
                if path == "/api/forms":
                    return self._json(200, call_tool("form_info", {}, self.app.ctx).to_dict())
                if path == "/api/tools":
                    return self._json(200, {"tools": [t.to_dict() for t in TOOLS.values()]})
                return self._json(404, {"error": {"code": "NOT_FOUND", "message": path}})
            return self._static(path)
        except Exception as exc:
            return self._json(status_for(exc), error_body(exc))

    def do_POST(self) -> None:
        url = urlparse(self.path)
        path = url.path
        stream = parse_qs(url.query).get("stream", ["0"])[0] in ("1", "true") or \
            "text/event-stream" in self.headers.get("Accept", "")
        if not path.startswith("/api/"):
            return self._json(404, {"error": {"code": "NOT_FOUND", "message": path}})
        if not self._authorised():
            return self._json(401, {"error": {"code": "UNAUTHORIZED", "message": "missing or wrong token"}})
        try:
            body = self._body()
            if path == "/api/compose":
                req = CompositionRequest.from_dict(body)
                return self._long(lambda emit: self.app.composer.compose(req, on_event=emit).to_dict(), stream)
            if path == "/api/chat":
                message = str(body.get("message", ""))
                history = body.get("history") or []
                if not message.strip():
                    raise InvalidRequest("message is empty")
                if not isinstance(history, list):
                    raise InvalidRequest("history must be a list of messages")
                return self._long(lambda emit: self.app.agent.ask(message, history, on_event=emit).to_dict(),
                                  stream)
            if path == "/api/verify":
                return self._tool("verify_poem", body)
            if path.startswith("/api/tools/"):
                return self._tool(path.rsplit("/", 1)[1], body)
            return self._json(404, {"error": {"code": "NOT_FOUND", "message": path}})
        except Exception as exc:
            return self._json(status_for(exc), error_body(exc))

    def _tool(self, name: str, args: Dict[str, Any]) -> None:
        if name not in TOOLS:
            return self._json(404, {"error": {"code": "UNKNOWN_TOOL", "message": name}})
        if not TOOLS[name].read_only:
            return self._long(lambda emit: call_tool(name, args, ToolContext(
                lib=self.app.lib, llm=self.app.llm, on_event=emit)).to_dict(), False)
        outcome = call_tool(name, args, self.app.ctx)
        status = 200 if outcome.ok else (400 if (outcome.error or {}).get("code") in
                                          ("INVALID_REQUEST", "UNKNOWN_MOOD", "UNKNOWN_FORM", "RHYME_ERROR")
                                          else 500)
        return self._json(status, outcome.to_dict())

    def _long(self, work: Callable[[Callable[[Dict[str, Any]], None]], Dict[str, Any]], stream: bool) -> None:
        """Run a long call under the concurrency limit, as JSON or as server-sent events."""
        if not self.app.slots.acquire(blocking=False):
            return self._json(429, {"error": {"code": "BUSY", "message": "too many runs in progress; retry shortly"}})
        try:
            if not stream:
                try:
                    return self._json(200, work(lambda ev: None))
                except Exception as exc:
                    return self._json(status_for(exc), error_body(exc))
            self._sse(work)
        finally:
            self.app.slots.release()

    def _sse(self, work: Callable[[Callable[[Dict[str, Any]], None]], Dict[str, Any]]) -> None:
        events: queue.Queue[Tuple[str, Any]] = queue.Queue()

        def run() -> None:
            try:
                events.put(("result", work(lambda ev: events.put(("event", ev)))))
            except Exception as exc:
                events.put(("error", (status_for(exc), error_body(exc))))

        worker = threading.Thread(target=run, name="tuiqiao-run", daemon=True)
        worker.start()
        self._headers(200, "text/event-stream; charset=utf-8", extra={"Connection": "close",
                                                                      "X-Accel-Buffering": "no"})
        self.close_connection = True
        alive = True
        while True:
            try:
                kind, payload = events.get(timeout=KEEPALIVE_S)
            except queue.Empty:
                alive = alive and self._write(": keepalive\n\n")
                continue
            if kind == "event":
                if alive and not (payload.get("type") == "llm" and payload.get("kind") in ("thinking",)):
                    alive = self._write(f"event: {payload.get('type', 'message')}\n"
                                        f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n")
                continue
            if kind == "result":
                self._write(f"event: done\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n")
            else:
                status, body = payload
                self._write(f"event: failed\ndata: {json.dumps({'status': status, **body}, ensure_ascii=False)}\n\n")
            return

    def _write(self, text: str) -> bool:
        try:
            self.wfile.write(text.encode("utf-8"))
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return False          # the client went away; the run finishes and is discarded

    def _static(self, path: str) -> None:
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        if rel.startswith("static/"):
            rel = rel[len("static/"):]
        target = (STATIC / rel).resolve()
        if STATIC.resolve() not in target.parents or not target.is_file():
            return self._json(404, {"error": {"code": "NOT_FOUND", "message": path}})
        data = target.read_bytes()
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        # The policy rides on every asset, so an SVG opened on its own cannot run script either.
        self._headers(200, ctype, len(data), {"Content-Security-Policy": CSP})
        self.wfile.write(data)


def _is_loopback(host: str) -> bool:
    if host in ("localhost", ""):
        return host == "localhost"
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def make_server(host: str = "127.0.0.1", port: int = 8765, *, settings: Optional[Settings] = None,
                backend: Optional[str] = None, verbose: bool = False) -> ThreadingHTTPServer:
    settings = settings or get_settings()
    if not _is_loopback(host) and not settings.server_token:
        raise InvalidRequest(f"refusing to serve on {host} without TUIQIAO_SERVER_TOKEN; "
                             "set a token or bind to 127.0.0.1")
    app = App(settings, backend)
    handler = type("TuiqiaoHandler", (Handler,), {"app": app})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    server.verbose = verbose  # type: ignore[attr-defined]
    return server


def serve(host: str = "127.0.0.1", port: int = 8765, *, backend: Optional[str] = None,
          verbose: bool = False, echo: Callable[[str], None] = print) -> None:
    server = make_server(host, port, backend=backend, verbose=verbose)
    app: App = server.RequestHandlerClass.app  # type: ignore[attr-defined]
    echo(f"推敲 Tuiqiao {__version__} — backend: {app.llm.name} — http://{host}:{server.server_address[1]}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


__all__ = ["App", "Handler", "make_server", "serve", "status_for"]
