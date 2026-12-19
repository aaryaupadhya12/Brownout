"""Brownout's MCP core: one tool server, three transports, every call logged. Standard library only.

Spec: Docs/MCP_ARCHITECTURE.md section 3 (Antigravity, commit 0978452) and MCP 2026-07-28, the
stateless revision: no initialize handshake and no sessions. Each request carries its protocol
version in params._meta, and `server/discover` replaces initialize. Older clients still get
`initialize` with the old meaning (a "dual-era" server), so Claude Code and tools/sandbox_mcp.py-era
clients keep working.

    mcp = BrownoutMCP("finqa-tools")

    @mcp.tool(is_terminal=True)
    def submit_answer(answer: str):
        "Submit the final answer."
        return ToolResult("submitted", {"submission": {"answer": answer}})

    mcp.call_inproc("submit_answer", {"answer": "42"})     # 1. inproc: no I/O at all (RL, 512 threads)
    mcp.serve_http(port=0)                                  # 2. streamable HTTP: POST /mcp, stateless
    mcp.serve_stdio()                                       # 3. stdio: one JSON message per line

A tool returns a ToolResult, or a str (the text), or a dict (structuredContent, with its JSON as
the text). The model reads `content`; verifiers read `structuredContent` from the trace
(src/mcp_env.py puts it in final_state["mcp_calls"]).

D6 (RESEARCH_BIBLE.md): every tools/call is logged with its full structuredContent; the text and
the arguments are cut at MAX_LOG_CHARS (100,000), and `truncated` says when that happened.

Run a drop-in experiment folder's tools as a server (src/registry.py loads the folder):
    python -m src.mcp_core --folder experiments/exp01 --task-id t1            # stdio
    python -m src.mcp_core --folder experiments/exp01 --task-id t1 --http 8770
    python -m src.mcp_core --folder experiments/exp01 --list                  # check it loads: tools + tasks
"""

from __future__ import annotations

import argparse
import base64
import inspect
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

PROTOCOL_VERSION = "2026-07-28"
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")    # answered via initialize
SUPPORTED_VERSIONS = (PROTOCOL_VERSION,) + LEGACY_VERSIONS
META = "io.modelcontextprotocol/"
TERMINAL = "io.brownout/terminal"      # tool _meta key: calling this tool ends the episode
MAX_LOG_CHARS = 100_000
MAX_BODY = 10 * 1024 * 1024

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
HEADER_MISMATCH, UNSUPPORTED_VERSION = -32020, -32022


class McpError(Exception):
    """A JSON-RPC error answer: the server understood the request and refused it."""
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(f"{code}: {message}")
        self.code, self.message, self.data = code, message, data


class McpTransportError(Exception):
    """The transport broke (refused connection, dead process, timeout, bad bytes): infrastructure,
    never the model's fault. McpEnv lets it propagate, so the harness records an env error."""


@dataclass
class ToolResult:
    text: str
    structured: dict | None = None
    is_error: bool = False


def as_result(value: Any) -> ToolResult:
    if isinstance(value, ToolResult):
        return value
    if value is None:
        return ToolResult("")
    if isinstance(value, dict):
        return ToolResult(json.dumps(value, default=str), structured=value)
    return ToolResult(str(value))


def cap(value: Any, limit: int = MAX_LOG_CHARS) -> tuple[Any, bool]:
    """(value, truncated): strings longer than `limit` keep their first `limit` characters."""
    if isinstance(value, str) and len(value) > limit:
        return value[:limit], True
    return value, False


_JSON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean", list: "array", dict: "object"}


def schema_from_signature(fn: Callable) -> dict:
    """inputSchema from fn's parameters: annotated str/int/float/bool/list/dict, else string.
    Parameters without a default are required; nothing else is accepted."""
    props, required = {}, []
    for p in inspect.signature(fn).parameters.values():
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        ann = p.annotation if not isinstance(p.annotation, str) else {
            "str": str, "int": int, "float": float, "bool": bool, "list": list, "dict": dict}.get(p.annotation, str)
        props[p.name] = {"type": _JSON_TYPES.get(ann, "string")}
        if p.default is p.empty:
            required.append(p.name)
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


@dataclass
class Tool:
    name: str
    fn: Callable[..., Any]
    description: str
    input_schema: dict
    read_only: bool = True
    is_terminal: bool = False
    title: str | None = None
    output_schema: dict | None = None

    def describe(self) -> dict:
        d = {"name": self.name, "description": self.description, "inputSchema": self.input_schema,
             "annotations": {"readOnlyHint": self.read_only, "destructiveHint": False,
                             "idempotentHint": self.read_only}}
        if self.title:
            d["title"] = self.title
        if self.output_schema:
            d["outputSchema"] = self.output_schema
        if self.is_terminal:
            d["_meta"] = {TERMINAL: True}
        return d

    def bad_arguments(self, args: dict) -> str | None:
        """A message when args break the schema's required/additionalProperties (no deep checks)."""
        missing = [k for k in self.input_schema.get("required", []) if k not in args]
        if missing:
            return f"missing required argument(s): {', '.join(missing)}"
        if self.input_schema.get("additionalProperties") is False:
            extra = sorted(set(args) - set(self.input_schema.get("properties", {})))
            if extra:
                return f"unknown argument(s): {', '.join(extra)}"
        return None


def _reply(mid, result=None, error: McpError | None = None) -> dict:
    if error is not None:
        e = {"code": error.code, "message": error.message}
        if error.data is not None:
            e["data"] = error.data
        return {"jsonrpc": "2.0", "id": mid, "error": e}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


class BrownoutMCP:
    """One MCP tool server. Stateless per request: anything a tool needs about the episode comes
    from the factory that built this server (make_mcp(task)), never from a connection."""

    def __init__(self, name: str = "brownout-mcp", version: str = "0.1.0", instructions: str | None = None,
                 log_path: str | None = None, max_log_chars: int = MAX_LOG_CHARS):
        self.name, self.version, self.instructions = name, version, instructions
        self.log_path, self.max_log_chars = log_path, max_log_chars
        self.tools: dict[str, Tool] = {}
        self.calls: list[dict] = []        # D6 log, newest last
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- tools
    def tool(self, name: str | None = None, description: str | None = None, input_schema: dict | None = None,
             read_only: bool = True, is_terminal: bool = False, title: str | None = None,
             output_schema: dict | None = None):
        def mark(fn):
            self.add_tool(fn, name, description, input_schema, read_only, is_terminal, title, output_schema)
            return fn
        return mark

    def add_tool(self, fn, name=None, description=None, input_schema=None, read_only=True,
                 is_terminal=False, title=None, output_schema=None) -> Tool:
        name = name or fn.__name__
        if name in self.tools:
            raise ValueError(f"tool {name!r} is already registered")
        t = Tool(name, fn, description or inspect.cleandoc(fn.__doc__ or name),
                 input_schema or schema_from_signature(fn), read_only, is_terminal, title, output_schema)
        self.tools[name] = t
        return t

    def call_tool(self, name: str, args: dict) -> dict:
        """Run one tool and log it. A tool that raises or gets bad arguments is a tool error
        (isError: true, the model sees it), not a protocol error."""
        tool = self.tools[name]
        t0 = time.perf_counter()
        problem = tool.bad_arguments(args)
        if problem:
            res = ToolResult(f"invalid arguments for {name}: {problem}", is_error=True)
        else:
            try:
                res = as_result(tool.fn(**args))
            except Exception as e:                       # the tool's own failure, reported to the model
                res = ToolResult(f"tool {name} failed: {type(e).__name__}: {e}", is_error=True)
        self._log(name, args, res, time.perf_counter() - t0)
        out = {"resultType": "complete", "content": [{"type": "text", "text": res.text}], "isError": res.is_error}
        if res.structured is not None:
            out["structuredContent"] = res.structured
        return out

    def _log(self, name: str, args: dict, res: ToolResult, seconds: float) -> None:
        rec = call_record(name, args, res.text, res.structured, res.is_error, seconds, self.max_log_chars)
        with self._lock:
            self.calls.append(rec)
            if self.log_path:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, default=str) + "\n")

    # ---------------------------------------------------------------- JSON-RPC
    def handle_message(self, msg: Any) -> dict | None:
        """One JSON-RPC message in, its answer out (None for notifications and stray responses)."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _reply(msg.get("id") if isinstance(msg, dict) else None,
                          error=McpError(INVALID_REQUEST, "not a JSON-RPC 2.0 message"))
        if "method" not in msg:
            return None                                  # a response from the client: nothing to do
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:
            return None                                  # notifications (initialized, cancelled): no answer
        try:
            return _reply(mid, self._dispatch(method, msg.get("params") or {}))
        except McpError as e:
            return _reply(mid, error=e)
        except Exception as e:                           # a bug in this server, not in a tool
            return _reply(mid, error=McpError(INTERNAL_ERROR, f"{type(e).__name__}: {e}"))

    def _dispatch(self, method: str, params: dict) -> dict:
        if not isinstance(params, dict):
            raise McpError(INVALID_PARAMS, "params must be an object")
        requested = (params.get("_meta") or {}).get(META + "protocolVersion")
        if requested is not None and requested not in SUPPORTED_VERSIONS:
            raise McpError(UNSUPPORTED_VERSION, f"unsupported protocol version {requested}",
                           {"supported": list(SUPPORTED_VERSIONS), "requested": requested})
        info = {"name": self.name, "version": self.version}
        if method == "server/discover":
            out = {"resultType": "complete", "supportedVersions": list(SUPPORTED_VERSIONS),
                   "capabilities": {"tools": {"listChanged": False}}, "_meta": {META + "serverInfo": info}}
            if self.instructions:
                out["instructions"] = self.instructions
            return out
        if method == "initialize":                       # legacy clients (before 2026-07-28)
            asked = params.get("protocolVersion")
            out = {"protocolVersion": asked if asked in LEGACY_VERSIONS else LEGACY_VERSIONS[0],
                   "capabilities": {"tools": {"listChanged": False}}, "serverInfo": info}
            if self.instructions:
                out["instructions"] = self.instructions
            return out
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"resultType": "complete", "tools": [t.describe() for t in self.tools.values()]}
        if method == "tools/call":
            name, args = params.get("name"), params.get("arguments") or {}
            if name not in self.tools:
                raise McpError(INVALID_PARAMS, f"Unknown tool: {name}")
            if not isinstance(args, dict):
                raise McpError(INVALID_PARAMS, "arguments must be an object")
            return self.call_tool(name, args)
        raise McpError(METHOD_NOT_FOUND, f"Method not found: {method}")

    # ---------------------------------------------------------------- transports
    def call_inproc(self, name: str, args: dict | None = None) -> dict:
        """Transport 1: a tools/call result, in memory. Raises McpError like the other transports."""
        return InprocClient(self).call_tool(name, args or {})

    def serve_stdio(self, stdin=None, stdout=None) -> None:
        """Transport 3: one JSON message per line on stdin, answers on stdout, until stdin closes."""
        stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
        for line in stdin:
            if not line.strip():
                continue
            try:
                reply = self.handle_message(json.loads(line))
            except json.JSONDecodeError:
                reply = _reply(None, error=McpError(PARSE_ERROR, "parse error"))
            if reply is not None:
                stdout.write(json.dumps(reply, default=str) + "\n")
                stdout.flush()

    def serve_http(self, host: str = "127.0.0.1", port: int = 0, block: bool = False,
                   allowed_origins: tuple[str, ...] = ()) -> "HttpServer":
        """Transport 2: stateless streamable HTTP at POST /mcp. port=0 picks a free port (see .url).
        block=False serves from a daemon thread and returns at once."""
        srv = HttpServer(self, host, port, allowed_origins)
        if block:
            srv.httpd.serve_forever()
        else:
            threading.Thread(target=srv.httpd.serve_forever, daemon=True, name=f"mcp-http-{srv.port}").start()
        return srv


def call_record(name, args, text, structured, is_error, seconds, limit=MAX_LOG_CHARS) -> dict:
    """The D6 log line, the same for the server's log and McpEnv's trace."""
    truncated = False
    logged_args = {}
    for k, v in (args or {}).items():
        logged_args[k], cut = cap(v, limit)
        truncated |= cut
    result, cut = cap(text, limit)
    return {"ts": round(time.time(), 3), "tool": name, "args": logged_args, "result": result,
            "structured": structured, "is_error": bool(is_error), "truncated": truncated or cut,
            "seconds": round(seconds, 4)}


# -------------------------------------------------------------------- HTTP server
_LOOPBACK = ("127.0.0.1", "localhost", "::1", "[::1]")


def _host_only(value: str) -> str:
    value = value.strip().lower()
    if value.startswith("["):                            # [::1]:8770
        return value.split("]")[0] + "]"
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def decode_name(value: str) -> str:
    """Mcp-Name values that are not plain ASCII arrive as =?base64?<b64>?=."""
    if value.startswith("=?base64?") and value.endswith("?="):
        return base64.b64decode(value[9:-2]).decode("utf-8")
    return value


def encode_name(value: str) -> str:
    if value.isascii() and value.isprintable():
        return value
    return "=?base64?" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "?="


class HttpServer:
    def __init__(self, mcp: BrownoutMCP, host: str, port: int, allowed_origins: tuple[str, ...]):
        self.mcp, self.allowed_origins = mcp, allowed_origins
        self.loopback = host in _LOOPBACK
        self.httpd = ThreadingHTTPServer((host, port), self._handler())
        self.httpd.daemon_threads = True
        self.host, self.port = host, self.httpd.server_address[1]
        self.url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{self.port}/mcp"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def origin_ok(self, origin: str | None) -> bool:
        if not origin:
            return True                                  # not a browser: nothing to check
        if origin in self.allowed_origins:
            return True
        rest = origin.split("://", 1)[-1]
        return _host_only(rest) in _LOOPBACK

    def _handler(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):                   # quiet: the call log is the record
                pass

            def _send(self, status: int, body: dict | None = None):
                data = b"" if body is None else json.dumps(body, default=str).encode("utf-8")
                self.send_response(status)
                if body is not None:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _refuse(self, status: int, code: int, message: str, mid=None):
                self._send(status, _reply(mid, error=McpError(code, message)))

            def do_GET(self):                            # 2026-07-28 removed the GET stream
                self.send_response(405)
                self.send_header("Allow", "POST")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_POST(self):
                if self.path.split("?")[0] != "/mcp":
                    return self._send(404, None)
                # DNS rebinding: a loopback server answers only to loopback host names
                if outer.loopback and _host_only(self.headers.get("Host", "")) not in _LOOPBACK:
                    return self._refuse(403, INVALID_REQUEST, "host not allowed")
                if not outer.origin_ok(self.headers.get("Origin")):
                    return self._refuse(403, INVALID_REQUEST, "origin not allowed")
                try:
                    n = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    n = -1
                if n < 0 or n > MAX_BODY:
                    return self._refuse(413 if n > MAX_BODY else 400, INVALID_REQUEST, "bad Content-Length")
                try:
                    msg = json.loads(self.rfile.read(n).decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    return self._refuse(400, PARSE_ERROR, "parse error")
                if not isinstance(msg, dict):
                    return self._refuse(400, INVALID_REQUEST, "one JSON-RPC message per request")
                problem = header_problem(self.headers, msg)
                if problem:
                    return self._refuse(400, HEADER_MISMATCH, problem, msg.get("id"))
                reply = outer.mcp.handle_message(msg)
                if reply is None:
                    return self._send(202, None)
                code = (reply.get("error") or {}).get("code")
                status = 404 if code == METHOD_NOT_FOUND else 400 if code in (
                    UNSUPPORTED_VERSION, PARSE_ERROR, INVALID_REQUEST) else 200
                self._send(status, reply)

        return Handler


def header_problem(headers, msg: dict) -> str | None:
    """2026-07-28: Mcp-Method must equal the body's method, Mcp-Name the tool name, and
    MCP-Protocol-Version the body's _meta version. Required on modern requests; a legacy
    request (no _meta version) may leave them out."""
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    body_version = (params.get("_meta") or {}).get(META + "protocolVersion")
    h_method, h_name, h_version = (headers.get("Mcp-Method"), headers.get("Mcp-Name"),
                                   headers.get("MCP-Protocol-Version"))
    modern = body_version == PROTOCOL_VERSION
    if "method" in msg and "id" in msg and modern and h_method is None:
        return "missing Mcp-Method header"
    if h_method is not None and h_method != msg.get("method"):
        return f"Mcp-Method {h_method!r} does not match the body's method {msg.get('method')!r}"
    if msg.get("method") == "tools/call":
        if modern and h_name is None:
            return "missing Mcp-Name header"
        try:
            if h_name is not None and decode_name(h_name) != params.get("name"):
                return f"Mcp-Name does not match the tool name {params.get('name')!r}"
        except (ValueError, UnicodeDecodeError):
            return "Mcp-Name is not valid base64"
    if h_version is not None and body_version is not None and h_version != body_version:
        return f"MCP-Protocol-Version {h_version!r} does not match the body's {body_version!r}"
    return None


# -------------------------------------------------------------------- clients
class McpClient:
    """Shared client logic: request ids, the per-request _meta, era detection, tools."""
    client_info = {"name": "brownout", "version": "0.1.0"}

    def __init__(self):
        self.version = PROTOCOL_VERSION
        self.legacy = False
        self.server_info: dict = {}
        self._next = 0
        self._ids = threading.Lock()

    def _id(self) -> int:
        with self._ids:
            self._next += 1
            return self._next

    def _params(self, params: dict | None) -> dict:
        params = dict(params or {})
        if not self.legacy:
            meta = dict(params.get("_meta") or {})
            meta.setdefault(META + "protocolVersion", self.version)
            meta.setdefault(META + "clientInfo", self.client_info)
            meta.setdefault(META + "clientCapabilities", {})
            params["_meta"] = meta
        return params

    def request(self, method: str, params: dict | None = None) -> dict:
        msg = {"jsonrpc": "2.0", "id": self._id(), "method": method, "params": self._params(params)}
        reply = self._exchange(msg)
        if not isinstance(reply, dict):
            raise McpTransportError(f"{method}: not a JSON-RPC answer: {reply!r:.200}")
        if "error" in reply:
            e = reply["error"] or {}
            raise McpError(e.get("code", INTERNAL_ERROR), e.get("message", ""), e.get("data"))
        if "result" not in reply:
            raise McpTransportError(f"{method}: answer has neither result nor error")
        return reply["result"]

    def notify(self, method: str, params: dict | None = None) -> None:
        self._send_only({"jsonrpc": "2.0", "method": method, "params": self._params(params)})

    def connect(self) -> dict:
        """server/discover first; a server that does not know it is legacy: initialize instead.
        Returns the server info."""
        try:
            res = self.request("server/discover")
            self.server_info = (res.get("_meta") or {}).get(META + "serverInfo", {})
            return self.server_info
        except McpError as e:
            if e.code == UNSUPPORTED_VERSION:            # modern server, other version: never fall back
                supported = (e.data or {}).get("supported") or []
                raise McpTransportError(f"server speaks {supported}, client {self.version}") from e
        self.legacy = True
        res = self.request("initialize", {"protocolVersion": LEGACY_VERSIONS[0], "capabilities": {},
                                          "clientInfo": self.client_info})
        self.notify("notifications/initialized")
        self.server_info = res.get("serverInfo", {})
        return self.server_info

    def list_tools(self) -> list[dict]:
        tools, cursor = [], None
        while True:
            res = self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools += res.get("tools", [])
            cursor = res.get("nextCursor")
            if not cursor:
                return tools

    def call_tool(self, name: str, args: dict) -> dict:
        return self.request("tools/call", {"name": name, "arguments": args})

    def close(self) -> None:
        pass

    def _exchange(self, msg: dict) -> Any:
        raise NotImplementedError

    def _send_only(self, msg: dict) -> None:
        self._exchange(msg)


class InprocClient(McpClient):
    """Transport 1. The messages are still JSON-shaped dicts, but nothing is serialized."""
    def __init__(self, server: BrownoutMCP):
        super().__init__()
        self.server = server

    def _exchange(self, msg):
        return self.server.handle_message(msg)


class HttpClient(McpClient):
    """Transport 2: POST every message to url. Accepts a JSON or an event-stream answer."""
    def __init__(self, url: str, timeout: float = 60.0):
        super().__init__()
        self.url, self.timeout = url, timeout

    def _exchange(self, msg):
        params = msg.get("params") or {}
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "Mcp-Method": msg.get("method", "")}
        if not self.legacy:
            headers["MCP-Protocol-Version"] = self.version
        if msg.get("method") == "tools/call":
            headers["Mcp-Name"] = encode_name(str(params.get("name", "")))
        req = urllib.request.Request(self.url, json.dumps(msg).encode("utf-8"), headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body, ctype = r.read(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            body, ctype = e.read(), e.headers.get("Content-Type", "")
            if not body or "json" not in ctype:
                raise McpTransportError(f"HTTP {e.code} from {self.url}") from e
        except (urllib.error.URLError, OSError) as e:
            raise McpTransportError(f"{self.url}: {e}") from e
        if "id" not in msg:
            return None
        if "text/event-stream" in ctype:
            for line in body.decode("utf-8").splitlines():
                if line.startswith("data:"):
                    event = json.loads(line[5:].strip() or "null")
                    if isinstance(event, dict) and event.get("id") == msg["id"]:
                        return event
            raise McpTransportError("event stream ended without the answer")
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise McpTransportError(f"bad JSON from {self.url}") from e


class StdioClient(McpClient):
    """Transport 3: a child process, one JSON message per line. Its stderr goes to a file."""
    def __init__(self, command: list[str], cwd: str | None = None, env: dict | None = None, timeout: float = 60.0):
        super().__init__()
        self.timeout = timeout
        self._lines: queue.Queue = queue.Queue()
        try:
            self.proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1)
        except OSError as e:
            raise McpTransportError(f"cannot start {command[0]}: {e}") from e
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self._lines.put(line)
        self._lines.put(None)                            # EOF

    def _write(self, msg):
        try:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError) as e:
            raise McpTransportError(f"MCP server process is gone (exit {self.proc.poll()})") from e

    def _send_only(self, msg):
        self._write(msg)

    def _exchange(self, msg):
        self._write(msg)
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                line = self._lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                raise McpTransportError(f"no answer to {msg.get('method')} within {self.timeout:g}s") from None
            if line is None:
                raise McpTransportError(f"MCP server exited (code {self.proc.poll()})")
            try:
                reply = json.loads(line)
            except json.JSONDecodeError:
                raise McpTransportError(f"non-JSON line on the server's stdout: {line[:120]!r}") from None
            if isinstance(reply, dict) and reply.get("id") == msg.get("id") and "method" not in reply:
                return reply                             # skip server notifications and requests

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()                         # the reader thread ends at EOF


# -------------------------------------------------------------------- command line
def run_cli(make_server: Callable[[Any], BrownoutMCP] | BrownoutMCP, argv=None, task: Any = None) -> None:
    """`python tools.py --stdio` or `--http PORT` for a folder's own tools.py."""
    ap = argparse.ArgumentParser(description="serve these MCP tools")
    ap.add_argument("--stdio", action="store_true", help="serve on stdin/stdout (the default)")
    ap.add_argument("--http", type=int, metavar="PORT", help="serve POST /mcp on 127.0.0.1:PORT")
    a = ap.parse_args(argv)
    server = make_server if isinstance(make_server, BrownoutMCP) else make_server(task)
    if a.http is not None:
        srv = server.serve_http(port=a.http, block=False)
        print(f"MCP server at {srv.url}", file=sys.stderr, flush=True)
        threading.Event().wait()                         # until Ctrl+C
    else:
        server.serve_stdio()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="serve a drop-in experiment folder's MCP tools for one task")
    ap.add_argument("--folder", required=True)
    ap.add_argument("--task-id", default=None, help="the task the tools are built for (none: tools only)")
    ap.add_argument("--http", type=int, metavar="PORT")
    ap.add_argument("--list", action="store_true", help="print the env's tools and tasks, then exit")
    a = ap.parse_args(argv)
    from .registry import load_folder                    # here, so importing mcp_core stays cheap
    spec = load_folder(a.folder)
    if a.list:
        return print_listing(spec)
    task = None
    if a.task_id:
        task = next((t for t in spec.tasks().load() if t.id == a.task_id), None)
        if task is None:
            raise SystemExit(f"no task {a.task_id!r} in {a.folder}")
    run_cli(spec.mcp_factory, ["--http", str(a.http)] if a.http is not None else [], task)


def print_listing(spec) -> None:
    """What --list prints: enough to see a new env loads, before any episode runs."""
    server = spec.mcp_factory(None)
    tasks = spec.tasks().load()
    print(f"env {spec.name!r} from {spec.folder}")
    print(f"  transport {spec.config.get('transport', 'inproc')}, verifier {spec.verifier().name}")
    print(f"  {len(server.tools)} tools:")
    for t in server.tools.values():
        flags = ("  [ends the episode]" if t.is_terminal else "") + ("" if t.read_only else "  [writes]")
        args = ", ".join(t.input_schema.get("properties", {}))
        print(f"    {t.name}({args}){flags}: {t.description.splitlines()[0] if t.description else ''}")
    print(f"  {len(tasks)} tasks: {', '.join(t.id for t in tasks[:8])}{' ...' if len(tasks) > 8 else ''}")


if __name__ == "__main__":
    main()
