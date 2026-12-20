"""mcp-core: src/mcp_core.py (server, 3 transports, D6 log), src/mcp_env.py (McpEnv), drop-in folder
loading in src/registry.py, and the D6 cap in tools/sandbox_mcp.py. Offline: FakeModel and a
character-level TokenModel, a local port, a child Python process. No model calls."""

import json
import os
import shutil
import sys
import tempfile
import textwrap
import unittest
import urllib.error
import urllib.request

from src import registry
from src.fake_model import FakeModel, call, scripted
from src.harness import run_episode
from src.interface_v1 import Task
from src.mcp_core import (HEADER_MISMATCH, INVALID_PARAMS, MAX_LOG_CHARS, METHOD_NOT_FOUND, META,
                          PROTOCOL_VERSION, UNSUPPORTED_VERSION, BrownoutMCP, HttpClient, InprocClient,
                          McpError, ToolResult)
from src.mcp_env import McpEnv

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TOOLS = '''
import os
from src.mcp_core import BrownoutMCP, ToolResult

DOC = "A"
SYSTEM_PROMPT = "Answer from the table. Call submit_answer when done."

def make_mcp(task):
    mcp = BrownoutMCP("exp-test")
    tables = task.spec["tables"] if task is not None else {}

    @mcp.tool(description="Fetch the table for doc_id.")
    def get_table(doc_id: str):
        if doc_id not in tables:
            return ToolResult(f"no table {doc_id}", is_error=True)
        return ToolResult(tables[doc_id], {"doc_id": doc_id, "evidence_ids": [doc_id + "#t1"], "truncated": False})

    @mcp.tool(is_terminal=True, read_only=False)
    def submit_answer(answer: str):
        "Submit the final answer."
        return ToolResult("submitted", {"submission": {"answer": answer}})

    @mcp.tool(read_only=False)
    def crash():
        "Ends the server process (infra-failure test). Refuses to run in the test process itself."
        if str(os.getpid()) == os.environ.get("MCP_TEST_PARENT"):
            raise RuntimeError("crash() only runs in a child process")
        os._exit(3)

    return mcp
'''

TASKS = '''
from .tools import DOC          # relative import: the folder is a package of its own

def load(cfg):
    return [{"id": "t1", "spec": {"prompt": "What was revenue in doc " + DOC + "?",
                                  "tables": {DOC: "| revenue | 7 |"}, "gold": "7"}},
            {"id": "t2", "spec": {"prompt": "What was revenue in doc B?", "tables": {"B": "| revenue | 9 |"},
                                  "gold": "9"}}]
'''

VERIFIER = '''
from src.scoring import Verifier, metric, reward

class ExpVerifier(Verifier):
    name = "exp-test"
    version = "0.1.0"
    needs_env = False

    @reward()
    def correct(self, task, trace):
        return 1.0 if (trace.final_state.get("submission") or {}).get("answer") == task.spec["gold"] else 0.0

    @metric
    def grounded(self, task, trace):
        return (task.spec.get("prompt", "")[-2] + "#t1") in trace.final_state.get("evidence_ids_seen", [])
'''


def write_folder(root, name, config=None, config_name="config.json"):
    folder = os.path.join(root, name)
    os.makedirs(folder)
    for fname, text in (("tools.py", TOOLS), ("tasks.py", TASKS), ("verifier.py", VERIFIER)):
        with open(os.path.join(folder, fname), "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(text))
    if config is not None:
        with open(os.path.join(folder, config_name), "w", encoding="utf-8") as f:
            f.write(config if isinstance(config, str) else json.dumps(config))
    return folder


def stdio_command(folder):
    return [sys.executable, "-m", "src.mcp_core", "--folder", folder, "--task-id", "{task_id}"]


def solve_script():
    return [scripted(call("c1", "get_table", {"doc_id": "A"})),
            scripted(call("c2", "submit_answer", {"answer": "7"}))]


def post(url, body, headers=None):
    data = json.dumps(body).encode() if not isinstance(body, bytes) else body
    req = urllib.request.Request(url, data, {"Content-Type": "application/json", **(headers or {})}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        with e:
            raw = e.read()
        return e.code, (json.loads(raw) if raw else None)


def modern(method, params=None, mid=1):
    p = dict(params or {})
    p["_meta"] = {META + "protocolVersion": PROTOCOL_VERSION}
    return {"jsonrpc": "2.0", "id": mid, "method": method, "params": p}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["MCP_TEST_PARENT"] = str(os.getpid())
        cls.root = tempfile.mkdtemp(prefix="mcp-core-test-")
        cls.folder = write_folder(cls.root, "exp_table")
        cls.spec = registry.get(cls.folder)
        cls.task = next(t for t in cls.spec.tasks().load() if t.id == "t1")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)


class TestServer(Base):
    def server(self):
        return self.spec.mcp_factory(self.task)

    def test_discover_and_list(self):
        c = InprocClient(self.server())
        self.assertEqual(c.connect()["name"], "exp-test")
        self.assertFalse(c.legacy)
        tools = {t["name"]: t for t in c.list_tools()}
        self.assertEqual(set(tools), {"get_table", "submit_answer", "crash"})
        self.assertEqual(tools["get_table"]["inputSchema"]["required"], ["doc_id"])
        self.assertTrue(tools["get_table"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["submit_answer"]["_meta"]["io.brownout/terminal"])

    def test_call_returns_content_and_structured(self):
        res = self.server().call_inproc("get_table", {"doc_id": "A"})
        self.assertEqual(res["content"], [{"type": "text", "text": "| revenue | 7 |"}])
        self.assertEqual(res["structuredContent"]["evidence_ids"], ["A#t1"])
        self.assertFalse(res["isError"])

    def test_protocol_errors(self):
        s = self.server()
        with self.assertRaises(McpError) as e:
            s.call_inproc("nope", {})
        self.assertEqual(e.exception.code, INVALID_PARAMS)
        self.assertEqual(s.handle_message(modern("resources/list"))["error"]["code"], METHOD_NOT_FOUND)
        bad = modern("tools/list")
        bad["params"]["_meta"][META + "protocolVersion"] = "1999-01-01"
        err = s.handle_message(bad)["error"]
        self.assertEqual(err["code"], UNSUPPORTED_VERSION)
        self.assertIn(PROTOCOL_VERSION, err["data"]["supported"])
        self.assertIsNone(s.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_tool_failures_are_results_not_protocol_errors(self):
        s = self.server()
        missing = s.call_inproc("get_table", {})
        self.assertTrue(missing["isError"])
        self.assertIn("missing required argument", missing["content"][0]["text"])
        self.assertTrue(s.call_inproc("get_table", {"doc_id": "A", "x": 1})["isError"])
        crashed = s.call_inproc("crash", {})               # raises in this process: caught, reported
        self.assertTrue(crashed["isError"])
        self.assertIn("RuntimeError", crashed["content"][0]["text"])

    def test_legacy_initialize(self):
        r = self.server().handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                          "params": {"protocolVersion": "2025-06-18"}})["result"]
        self.assertEqual(r["protocolVersion"], "2025-06-18")
        self.assertEqual(r["serverInfo"]["name"], "exp-test")

    def test_d6_log_keeps_structured_and_caps_text(self):
        log = os.path.join(self.root, "calls.jsonl")
        s = BrownoutMCP("cap", log_path=log)

        @s.tool()
        def big(n: int):
            "Return n characters."
            return ToolResult("x" * n, {"evidence_ids": ["e1"]})

        s.call_inproc("big", {"n": 10})
        s.call_inproc("big", {"n": MAX_LOG_CHARS + 5})
        small, large = s.calls
        self.assertFalse(small["truncated"])
        self.assertTrue(large["truncated"])
        self.assertEqual(len(large["result"]), MAX_LOG_CHARS)
        self.assertEqual(large["structured"], {"evidence_ids": ["e1"]})
        self.assertEqual(set(small), {"ts", "tool", "args", "result", "structured", "is_error", "truncated", "seconds"})
        with open(log, encoding="utf-8") as f:
            self.assertEqual(len(f.readlines()), 2)

    def test_client_falls_back_to_initialize_for_a_legacy_server(self):
        sys.path.insert(0, os.path.join(REPO, "tools"))
        try:
            import sandbox_mcp
        finally:
            sys.path.pop(0)
        from src.sandboxes.fake import FakeBackend
        backend = FakeBackend()
        handle = backend.start("img", labels={})
        legacy = sandbox_mcp.Server(backend, handle, "/app", os.path.join(self.root, "legacy.jsonl"))
        c = InprocClient(legacy)                            # duck-typed: anything with handle_message
        self.assertEqual(c.connect()["name"], "brownout-sandbox")
        self.assertTrue(c.legacy)
        self.assertEqual({t["name"] for t in c.list_tools()}, {"bash", "read_file", "write_file"})


class TestHttp(Base):
    def setUp(self):
        self.srv = self.spec.mcp_factory(self.task).serve_http(port=0)
        self.addCleanup(self.srv.close)

    def test_client_round_trip(self):
        c = HttpClient(self.srv.url)
        c.connect()
        self.assertEqual(len(c.list_tools()), 3)
        res = c.call_tool("get_table", {"doc_id": "A"})
        self.assertEqual(res["structuredContent"]["evidence_ids"], ["A#t1"])

    def test_headers_must_match_the_body(self):
        body = modern("tools/call", {"name": "get_table", "arguments": {"doc_id": "A"}})
        ok = {"Mcp-Method": "tools/call", "Mcp-Name": "get_table", "MCP-Protocol-Version": PROTOCOL_VERSION}
        self.assertEqual(post(self.srv.url, body, ok)[0], 200)
        for wrong in ({**ok, "Mcp-Method": "tools/list"}, {**ok, "Mcp-Name": "submit_answer"},
                      {**ok, "MCP-Protocol-Version": "2025-06-18"}, {"Mcp-Method": "tools/call"}):
            status, reply = post(self.srv.url, body, wrong)
            self.assertEqual((status, reply["error"]["code"]), (400, HEADER_MISMATCH), wrong)

    def test_http_statuses(self):
        h = {"Mcp-Method": "resources/list", "MCP-Protocol-Version": PROTOCOL_VERSION}
        self.assertEqual(post(self.srv.url, modern("resources/list"), h)[0], 404)
        status, reply = post(self.srv.url, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual((status, reply), (202, None))
        self.assertEqual(post(self.srv.url, b"{not json")[0], 400)
        self.assertEqual(post(self.srv.url, modern("ping"), {"Mcp-Method": "ping", "Origin": "https://evil.example"})[0], 403)
        self.assertEqual(post(self.srv.url, modern("ping"), {"Mcp-Method": "ping", "Origin": "http://localhost:3000"})[0], 200)
        self.assertEqual(post(self.srv.url, modern("ping"), {"Mcp-Method": "ping", "Host": "attacker.example"})[0], 403)
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(self.srv.url, timeout=10)
        e.exception.close()
        self.assertEqual(e.exception.code, 405)


class TestEpisodes(Base):
    """One episode, three transports: the same trace facts and the same reward."""

    def run_with(self, env):
        model = FakeModel(solve_script())
        traj = run_episode(env, self.task, model, max_turns=4, verifier=self.spec.verifier())
        self.assertEqual(traj.errors, [], traj.errors)
        return traj

    def envs(self):
        f = self.spec.mcp_factory
        return {"inproc": self.spec.env(),
                "http": McpEnv(f, transport="http", system_prompt="s"),
                "stdio": McpEnv(f, transport="stdio", command=stdio_command(self.folder), cwd=REPO,
                                system_prompt="s")}

    def test_same_episode_on_every_transport(self):
        seen = {}
        for name, env in self.envs().items():
            traj = self.run_with(env)
            fs = traj.final_state
            self.assertEqual(fs["transport"], name)
            self.assertEqual((traj.grader.reward, traj.ended_by), (1.0, "submit"), name)
            self.assertTrue(traj.grader.signals["grounded"], name)
            self.assertEqual(fs["submission"], {"answer": "7"})
            self.assertEqual(fs["evidence_ids_seen"], ["A#t1"])
            self.assertEqual([c["tool"] for c in fs["mcp_calls"]], ["get_table", "submit_answer"])
            seen[name] = [s.observation for s in traj.steps]
        self.assertEqual(seen["inproc"], seen["http"])
        self.assertEqual(seen["inproc"], seen["stdio"])

    def test_model_sees_text_not_structured_content(self):
        traj = self.run_with(self.spec.env())
        tool_msgs = [m["payload"]["content"] for m in traj.messages if m["payload"].get("role") == "tool"]
        self.assertEqual(json.loads(tool_msgs[0]), {"output": "| revenue | 7 |", "is_error": False})
        self.assertNotIn("evidence_ids", "".join(tool_msgs))

    def test_schema_before_reset_and_unknown_tool(self):
        env = self.spec.env()
        names = [t["function"]["name"] for t in env.tool_schema()]      # before reset, as plan_episode does
        self.assertEqual(names, ["get_table", "submit_answer", "crash"])
        env.reset(self.task)
        self.assertEqual(env.step("nope", {}), {"output": "Unknown tool: nope", "is_error": True})
        self.assertFalse(env.done)
        env.close()

    def test_dead_server_is_an_env_error(self):
        env = McpEnv(self.spec.mcp_factory, transport="stdio", command=stdio_command(self.folder), cwd=REPO)
        model = FakeModel([scripted(call("c1", "crash", {}))])
        traj = run_episode(env, self.task, model, max_turns=3, verifier=self.spec.verifier())
        self.assertEqual(traj.ended_by, "error")
        self.assertEqual([(e.where, e.type) for e in traj.errors], [("env", "McpTransportError")])

    def test_flat_yaml_config_selects_stdio(self):
        folder = write_folder(self.root, "exp_yaml", "name: exp-yaml\ntransport: stdio  # a comment\ntimeout: 30\n",
                              config_name="config.yaml")
        spec = registry.get(folder)
        self.assertEqual(spec.name, "exp-yaml")
        self.assertEqual(spec.config, {"name": "exp-yaml", "transport": "stdio", "timeout": 30})
        traj = self.run_with(spec.env())
        self.assertEqual((traj.final_state["transport"], traj.grader.reward), ("stdio", 1.0))

    def test_token_model_episode(self):
        """The RL path: a TokenModel (train/verl_bridge) drives an McpEnv; tool text is masked out."""
        from train.verl_bridge.token_model import TokenModel

        def enc(text):
            return [ord(c) for c in text]

        def render_prompt(messages, tools):
            return enc("".join(f"<{m['role']}>{m['content']}" for m in messages) + "<assistant>")

        def render_delta(messages):
            return enc("".join(f"<{m['role']}>{m.get('content', '')}" for m in messages) + "<assistant>")

        def parse(ids):
            text = "".join(map(chr, ids))
            if text.startswith("CALL "):
                _, name, arguments = text.split(" ", 2)
                return "", [(name, arguments)]
            return text, []

        replies = ['CALL get_table {"doc_id": "A"}', 'CALL submit_answer {"answer": "7"}']

        def generate(ids, sampling):
            out = enc(replies.pop(0))
            return out, [-0.5] * len(out)

        model = TokenModel("token", render_prompt, render_delta, generate, parse, sampling={"temperature": 1.0},
                           max_response_tokens=10_000, max_tokens_per_turn=4096)
        traj = run_episode(self.spec.env(), self.task, model, max_turns=4, verifier=self.spec.verifier())
        self.assertEqual((traj.grader.reward, traj.errors), (1.0, []))
        mask = model.output()["response_mask"]
        self.assertIn(0, mask)                              # tool output tokens: not trained on
        self.assertEqual(mask.count(1), sum(len(r) for r in ['CALL get_table {"doc_id": "A"}',
                                                            'CALL submit_answer {"answer": "7"}']))


class TestRegistry(Base):
    def test_names_still_win_and_unknown_still_raises(self):
        self.assertEqual(registry.get("brownout").name, "brownout")
        with self.assertRaises(KeyError):
            registry.get("no-such-env-or-folder")

    def test_folder_loads_once_with_its_tasks(self):
        self.assertIs(registry.get(self.folder), self.spec)
        self.assertEqual([t.id for t in self.spec.tasks().load()], ["t1", "t2"])
        self.assertIsInstance(self.task, Task)

    def test_folder_missing_a_file_says_which(self):
        folder = os.path.join(self.root, "broken")
        os.makedirs(folder)
        with open(os.path.join(folder, "tasks.py"), "w") as f:
            f.write("def load(cfg): return []\n")
        with self.assertRaises(FileNotFoundError) as e:
            registry.get(folder)
        self.assertIn("tools.py", str(e.exception))


FAKE = '''
def script(task):
    doc = task.spec["prompt"].split()[-1].rstrip("?")
    return [{"tool": "get_table", "args": {"doc_id": doc}},
            {"tool": "submit_answer", "args": {"answer": task.spec["gold"]}}]
'''


class TestFakeRun(Base):
    """python -m src.run <folder> --model fake: $0, a script per task from the folder's fake.py."""

    def test_scripted_by_fake_py(self):
        from src.run import fake_models, run_benchmark
        folder = write_folder(self.root, "exp_fake")
        with open(os.path.join(folder, "fake.py"), "w", encoding="utf-8") as f:
            f.write(FAKE)
        trajs = run_benchmark(folder, fake_models(registry.get(folder)), out_dir=None)
        self.assertEqual([(t.task_id, t.grader.reward, t.ended_by, t.model_id) for t in trajs],
                         [("t1", 1.0, "submit", "fake"), ("t2", 1.0, "submit", "fake")])

    def test_cli_without_a_script_is_a_plumbing_check(self):
        from src import run
        out = os.path.join(self.root, "runs-fake")
        run.main([self.folder, "--model", "fake", "--max-turns", "2", "--out", out])
        saved = sorted(os.listdir(out))
        self.assertEqual(len(saved), 2)
        with open(os.path.join(out, saved[0]), encoding="utf-8") as f:
            t = json.load(f)
        self.assertEqual((t["ended_by"], t["grader"]["reward"], t["grader"]["ok"]), ("max_turns", 0.0, True))

    def test_real_provider_still_required_otherwise(self):
        from src import run
        with self.assertRaises(SystemExit):
            run.main([self.folder, "--model", "some-model"])


class TestSandboxLogCap(unittest.TestCase):
    """D6 in tools/sandbox_mcp.py: 100,000 characters instead of 4,000, plus a truncated flag."""

    def test_cap_and_flag(self):
        sys.path.insert(0, os.path.join(REPO, "tools"))
        try:
            import sandbox_mcp
        finally:
            sys.path.pop(0)
        from src.sandboxes.base import ExecResult
        from src.sandboxes.fake import FakeBackend
        backend = FakeBackend(responder=lambda h, cmd, cwd, env: ExecResult(0, "y" * 20_000))
        handle = backend.start("img", labels={})
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "calls.jsonl")
            s = sandbox_mcp.Server(backend, handle, "/app", log)
            s.call("bash", {"command": "echo"})
            s.call("write_file", {"path": "f.txt", "content": "z" * (sandbox_mcp.MAX_LOG + 1)})
            with open(log, encoding="utf-8") as f:
                bash, write = [json.loads(line) for line in f]
        self.assertEqual(sandbox_mcp.MAX_LOG, 100_000)
        self.assertGreater(len(bash["result"]), 4000)       # was cut to 4,000 before D6
        self.assertFalse(bash["truncated"])
        self.assertTrue(write["truncated"])
        self.assertEqual(len(write["args"]["content"]), sandbox_mcp.MAX_LOG)
        self.assertEqual(set(bash), {"tool", "args", "result", "is_error", "seconds", "truncated"})


if __name__ == "__main__":
    unittest.main()
