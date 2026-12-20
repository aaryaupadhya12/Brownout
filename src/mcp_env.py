"""McpEnv: an Env (src/interface_v1.py) whose tools are an MCP server. Standard library only.

The same tools, three ways (src/mcp_core.py):

    McpEnv(make_mcp)                                   inproc: make_mcp(task) in this process
    McpEnv(make_mcp, transport="http")                 starts make_mcp(task) on a local port per episode
    McpEnv(url="http://host:8770/mcp", transport="http")      a server someone else runs
    McpEnv(command=[sys.executable, "-m", "src.mcp_core", "--folder", F, "--task-id", "{task_id}"],
           transport="stdio")                          a child process per episode

What the model sees: each tool result as {"output": <content text>, "is_error": bool}.
What the verifier sees, in final_state (snapshot): every call with its full structuredContent
("mcp_calls", D6-capped text), "evidence_ids_seen", and "submitted"/"submission". structuredContent
is NOT shown to the model unless show_structured=True: it is for verifiers (Docs/MCP_ARCHITECTURE.md 2.3).

A tool marked is_terminal (tool _meta "io.brownout/terminal", or terminal_tools=...) ends the
episode when it succeeds; its submission is structuredContent["submission"] if the tool gives one,
else the arguments it was called with.

The harness asks for tool_schema() before reset(), so the tools are first listed without a task:
make_mcp(None) must build the server (tool bodies run only on calls).

A broken transport raises McpTransportError out of reset()/step(): infrastructure, so the harness
records an env error and train/verl_bridge masks the sample out.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from .interface_v1 import Task
from .mcp_core import (TERMINAL, BrownoutMCP, HttpClient, InprocClient, McpClient, McpError, StdioClient,
                       call_record)

DEFAULT_SYSTEM_PROMPT = ("You are solving a task using the tools provided. Call tools to gather what you need, "
                         "then call the submit tool with your answer.")
TRANSPORTS = ("inproc", "http", "stdio")


def to_openai_tool(tool: dict) -> dict:
    """An MCP tools/list entry -> the function-tool schema Brownout's model clients send."""
    return {"type": "function", "function": {
        "name": tool["name"], "description": tool.get("description", ""),
        "parameters": tool.get("inputSchema") or {"type": "object", "properties": {}}}}


class McpEnv:
    def __init__(self, server_factory: Callable[[Task | None], BrownoutMCP] | None = None, *,
                 transport: str = "inproc", url: str | None = None, command: list[str] | None = None,
                 cwd: str | None = None, system_prompt: str = DEFAULT_SYSTEM_PROMPT,
                 prompt_fn: Callable[[Task], str] | None = None, terminal_tools: tuple[str, ...] = (),
                 show_structured: bool = False, timeout: float = 60.0):
        if transport not in TRANSPORTS:
            raise ValueError(f"transport must be one of {TRANSPORTS}, not {transport!r}")
        if transport == "inproc" and server_factory is None:
            raise ValueError("inproc needs server_factory")
        if transport == "http" and not (url or server_factory):
            raise ValueError("http needs url, or server_factory to start a local server")
        if transport == "stdio" and not command:
            raise ValueError("stdio needs command")
        self.factory, self.transport, self.url, self.command, self.cwd = server_factory, transport, url, command, cwd
        self.system_prompt, self.prompt_fn = system_prompt, prompt_fn
        self.extra_terminal, self.show_structured, self.timeout = tuple(terminal_tools), show_structured, timeout
        self._tools: list[dict] | None = None
        self._client: McpClient | None = None
        self._http = None                                 # an HttpServer this env started
        self._reset_state()

    def _reset_state(self):
        self._done = False
        self.submitted, self.submission = False, None
        self.calls: list[dict] = []
        self.evidence: list[str] = []

    # ---------------------------------------------------------------- connections
    def _open(self, task: Task | None) -> McpClient:
        if self.transport == "inproc":
            return InprocClient(self.factory(task))
        if self.transport == "http":
            if self.url:
                return HttpClient(self.url, self.timeout)
            self._http = self.factory(task).serve_http(port=0)
            return HttpClient(self._http.url, self.timeout)
        task_id = task.id if task is not None else ""
        return StdioClient([part.replace("{task_id}", task_id) for part in self.command], cwd=self.cwd,
                           timeout=self.timeout)

    def _close_transport(self):
        if self._client is not None:
            self._client.close()
            self._client = None
        if self._http is not None:
            self._http.close()
            self._http = None

    @property
    def terminal(self) -> set[str]:
        names = {t["name"] for t in self._tools or [] if (t.get("_meta") or {}).get(TERMINAL)}
        return names | set(self.extra_terminal)

    # ---------------------------------------------------------------- Env
    def tool_schema(self) -> list[dict[str, Any]]:
        if self._tools is None:
            if self.factory is not None:                  # list in memory: no port, no process
                client = InprocClient(self.factory(None))
            elif self.transport == "stdio" and any("{task_id}" in p for p in self.command):
                raise ValueError("stdio with a {task_id} command needs server_factory to list tools before reset()")
            else:
                client = self._open(None)
            try:
                client.connect()
                self._tools = client.list_tools()
            finally:
                client.close()
        return [to_openai_tool(t) for t in self._tools]

    def reset(self, task: Task) -> str:
        self._close_transport()
        self._reset_state()
        try:
            self._client = self._open(task)
            self._client.connect()
            self._tools = self._client.list_tools()
        except BaseException:
            self._close_transport()                       # no port or child process left behind
            raise
        if self.prompt_fn is not None:
            return self.prompt_fn(task)
        if "prompt" not in task.spec:
            raise KeyError(f"task {task.id} has no spec['prompt'] and the env has no prompt_fn")
        return task.spec["prompt"]

    def step(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        if self._client is None:
            raise RuntimeError("call reset() before step()")
        t0 = time.perf_counter()
        try:
            res = self._client.call_tool(tool, args)
            text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
            structured, is_error = res.get("structuredContent"), bool(res.get("isError"))
        except McpError as e:                             # unknown tool, bad params: the model's mistake
            text, structured, is_error = e.message, None, True
        self.calls.append(call_record(tool, args, text, structured, is_error, time.perf_counter() - t0))
        if isinstance(structured, dict):
            for eid in structured.get("evidence_ids") or []:
                if eid not in self.evidence:
                    self.evidence.append(eid)
        if tool in self.terminal and not is_error:
            self._done, self.submitted = True, True
            self.submission = structured["submission"] if isinstance(structured, dict) and "submission" in structured \
                else dict(args)
        out = {"output": text, "is_error": is_error}
        if self.show_structured and structured is not None:
            out["structured"] = structured
        return out

    def snapshot(self) -> dict[str, Any]:
        return {"submitted": self.submitted, "submission": self.submission, "transport": self.transport,
                "mcp_calls": list(self.calls), "evidence_ids_seen": list(self.evidence)}

    def close(self) -> None:
        self._close_transport()

    @property
    def done(self) -> bool:
        return self._done
