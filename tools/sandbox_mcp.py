"""Stdio MCP server: three tools that act inside one sandbox. Standard library only.

Claude Code starts it (see src/harbor/agents.py, ClaudeCodeAgent) with:
    python tools/sandbox_mcp.py --sandbox <id> --workdir /app --log calls.jsonl [--backend daytona]

The model gets bash / read_file / write_file, and nothing that touches this machine. Every call is
appended to --log as one JSON line (the episode's trace reads it back): args and result are cut
at MAX_LOG characters (the result keeps its end), and "truncated" says when either was cut.
"""

import argparse
import base64
import json
import os
import shlex
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.sandboxes import SandboxError, get_backend  # noqa: E402

MAX_OUT = 30_000
MAX_LOG = 100_000      # D6 (RESEARCH_BIBLE.md): the call log keeps up to 100,000 characters, was 4,000

TOOLS = [
    {"name": "bash",
     "description": ("Run a bash command in the task's Linux container and return its exit code, stdout and "
                     "stderr. Each call starts a fresh shell in the working directory: environment variables "
                     "and `cd` do not carry over, so chain them in one command. Output over 30,000 characters "
                     "is cut to its last 30,000. Commands are killed after `timeout_sec` (default 300, max 1800)."),
     "inputSchema": {"type": "object", "properties": {
         "command": {"type": "string", "description": "The bash command to run."},
         "timeout_sec": {"type": "integer", "description": "Seconds before the command is killed."}},
         "required": ["command"], "additionalProperties": False}},
    {"name": "read_file",
     "description": ("Read a text file from the container. Returns at most 30,000 characters from `offset` "
                     "(a character offset, default 0); says so when the file is longer. Fails if the path is "
                     "missing or is a directory."),
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "Absolute path, or relative to the working directory."},
         "offset": {"type": "integer", "description": "Character offset to start from."}},
         "required": ["path"], "additionalProperties": False}},
    {"name": "write_file",
     "description": ("Write a text file in the container, creating parent directories and replacing any "
                     "existing file. Returns the number of bytes written."),
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "Absolute path, or relative to the working directory."},
         "content": {"type": "string", "description": "The full new contents of the file."}},
         "required": ["path", "content"], "additionalProperties": False}},
]


class Server:
    def __init__(self, backend, handle, workdir, log_path):
        self.backend, self.handle, self.workdir, self.log_path = backend, handle, workdir, log_path

    def _path(self, p):
        return p if p.startswith("/") else f"{self.workdir.rstrip('/')}/{p}"

    def call(self, name, args):
        t0 = time.time()
        if name == "bash":
            timeout = max(1, min(int(args.get("timeout_sec") or 300), 1800))
            r = self.backend.exec(self.handle, args["command"], cwd=self.workdir, timeout=timeout)
            out = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
            if len(out) > MAX_OUT:
                out = "[output cut to its last 30000 characters]\n" + out[-MAX_OUT:]
            text = f"exit code: {'timeout' if r.timed_out else r.exit_code}\n{out}"
            error = not r.ok
        elif name == "read_file":
            path, off = self._path(args["path"]), max(0, int(args.get("offset") or 0))
            r = self.backend.exec(self.handle, f"test -f {shlex.quote(path)} && base64 -w0 {shlex.quote(path)}")
            if not r.ok:
                text, error = f"cannot read {path}: missing or not a regular file", True
            else:
                data = base64.b64decode(r.stdout).decode(errors="replace")
                chunk = data[off:off + MAX_OUT]
                more = len(data) - off - len(chunk)
                text = chunk + (f"\n[{more} more characters: read again with offset={off + len(chunk)}]" if more > 0 else "")
                error = False
        elif name == "write_file":
            path = self._path(args["path"])
            data = args["content"].encode()
            self.backend.put(self.handle, data, path)
            text, error = f"wrote {len(data)} bytes to {path}", False
        else:
            text, error = f"unknown tool {name}", True
        long_args = [k for k, v in args.items() if isinstance(v, str) and len(v) > MAX_LOG]
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"tool": name, "args": {k: (v[:MAX_LOG] if isinstance(v, str) else v) for k, v in args.items()},
                                "result": text[-MAX_LOG:], "is_error": error,
                                "seconds": round(time.time() - t0, 2),
                                "truncated": bool(long_args) or len(text) > MAX_LOG}) + "\n")
        return text, error

    def handle_message(self, msg):
        method, mid = msg.get("method"), msg.get("id")
        if mid is None:
            return None                      # notifications need no answer
        if method == "initialize":
            ver = (msg.get("params") or {}).get("protocolVersion", "2025-06-18")
            result = {"protocolVersion": ver, "capabilities": {"tools": {}},
                      "serverInfo": {"name": "brownout-sandbox", "version": "0.1.0"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            p = msg.get("params") or {}
            try:
                text, error = self.call(p.get("name"), p.get("arguments") or {})
            except (SandboxError, KeyError, ValueError) as e:
                text, error = f"tool failed: {e}", True
            result = {"content": [{"type": "text", "text": text}], "isError": error}
        elif method == "ping":
            result = {}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"no method {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def serve(self, stdin=sys.stdin, stdout=sys.stdout):
        for line in stdin:
            if not line.strip():
                continue
            try:
                reply = self.handle_message(json.loads(line))
            except json.JSONDecodeError:
                reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
            if reply is not None:
                stdout.write(json.dumps(reply) + "\n")
                stdout.flush()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sandbox", required=True)
    ap.add_argument("--workdir", default="/")
    ap.add_argument("--log", required=True)
    ap.add_argument("--backend", default="daytona")
    a = ap.parse_args()
    backend = get_backend(a.backend)
    Server(backend, backend.attach(a.sandbox), a.workdir, a.log).serve()


if __name__ == "__main__":
    main()
