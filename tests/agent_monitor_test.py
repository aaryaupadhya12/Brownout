"""tools/agent_monitor.py: what the hooks write, what the page and the brief flag, and that the server stays local.

Not shown here: the page rendering in a browser, and Antigravity actually calling agy-hook (needs a live session).
"""

import http.client
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer

from tools import agent_monitor as am
from tools import prod_bible as pb

# These tests build throwaway git repos. Under a git hook GIT_DIR and GIT_WORK_TREE are set, and every git call here
# would then hit the real repository (it did, on 2026-12-19), so drop them before anything runs.
for _name in [k for k in os.environ if k.startswith("GIT_")]:
    del os.environ[_name]

REGISTRY = {"cases": [{"id": "core", "title": "t", "why": "w", "status": "live", "version": "1.0.0",
                       "entry": ["pkg/core.py::keep"], "tests": ["tests/core_test.py"], "run": "r", "docs": "d",
                       "changelog": [{"version": "1.0.0", "date": "2026-12-17", "note": "n"}]}]}
BIBLE = """# Bible
## Part III — Log
### [2026-12-16] First
- **Type:** Decision
- **Author:** User
- **Next step:** Old step.

### [2026-12-17] Second
- **Type:** Release
- **Author:** Claude Code
- **Next step:** Restart Antigravity
  and check the denial.
"""


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        os.makedirs(os.path.join(self.d, "configs"))
        with open(os.path.join(self.d, "configs", "prod_cases.json"), "w") as f:
            json.dump(REGISTRY, f)
        os.makedirs(os.path.join(self.d, ".git"))
        with open(os.path.join(self.d, ".git", "HEAD"), "w") as f:
            f.write("ref: refs/heads/claude/agent-monitor\n")

    def test_redact_masks_secrets(self):
        cases = {"OPENAI_API_KEY=sk-abcdefghijklmnop123 python x": "sk-abcdef",
                 "curl -H 'Authorization: Bearer abcdefghijkl0987' x": "abcdefghijkl0987",
                 "git clone https://me:hunter22@github.com/x": "hunter22",
                 "tool --token s3cr3tvalue": "s3cr3tvalue",
                 "echo " + "gh" + "p_" + "abcdefghijklmnopqrstuvwxyz123": "p_abcdefghij"}   # built at run time
        for cmd, secret in cases.items():
            self.assertNotIn(secret, am.redact(cmd), cmd)
        self.assertNotIn("hunter2", am.redact("mysql --user x password=hunter2"))
        for harmless in ["git status", "- **Author:** User", "keyboard: ok", "$env:PATH"]:
            self.assertEqual(am.redact(harmless), harmless)

    def test_record_and_state(self):
        am.record(self.d, "claude-code", "Edit", {"file_path": os.path.join(self.d, "pkg", "core.py")}, "sess-123456789")
        am.record(self.d, "antigravity", "run_command", {"command": "git push origin main"}, "conv1", "deny", "rule 9")
        am.record(self.d, "claude-code", "Bash", {"command": "git commit --no-verify -m x"}, "sess-123456789")
        am.record(self.d, "antigravity", "write_to_file", {"file_path": os.path.join(self.d, "configs", "prod_cases.json")})
        am.record(self.d, "claude-code", "Bash", {"command": "python -m unittest"}, "sess-123456789")
        s = am.state(self.d, with_context=False)
        cc, agy = s["agents"]["claude-code"], s["agents"]["antigravity"]
        self.assertEqual((cc["events"], cc["denied"], cc["flagged"]), (3, 0, 1))
        self.assertEqual((agy["events"], agy["denied"], agy["flagged"]), (2, 1, 1))
        self.assertEqual(cc["cases"], [("core", 1)])
        self.assertEqual(cc["branch"], "claude/agent-monitor")
        self.assertEqual(cc["sessions"][0]["id"], "sess-123")
        self.assertEqual(s["feed"]["claude-code"][0]["target"], "python -m unittest")      # newest first
        levels = {e["target"]: (e["level"], " ".join(e["notes"])) for e in s["alerts"]}
        self.assertEqual(levels["git push origin main"][0], "deny")
        self.assertIn("rule 7", levels["git commit --no-verify -m x"][1])
        self.assertIn("registry", levels["configs/prod_cases.json"][1])
        self.assertNotIn("python -m unittest", levels)

    def test_bad_lines_are_skipped(self):
        am.record(self.d, "claude-code", "Bash", {"command": "ls"})
        with open(os.path.join(self.d, am.LOG), "a") as f:
            f.write("{half a line\n")
        self.assertEqual(len(am.read_events(self.d)), 1)

    def test_bible_log_reads_next_steps(self):
        with open(os.path.join(self.d, "PROD_BIBLE.md"), "w", encoding="utf-8") as f:
            f.write(BIBLE)
        log = am.bible_log(self.d, "PROD_BIBLE.md")
        self.assertEqual([e["title"] for e in log], ["[2026-12-17] Second", "[2026-12-16] First"])
        self.assertEqual(log[0]["next"], "Restart Antigravity and check the denial.")
        self.assertEqual(log[0]["author"], "Claude Code")
        self.assertEqual(am.bible_log(self.d, "MISSING.md"), [])

    def test_server_answers_only_local_hosts(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), am.make_handler(self.d))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]

        def get(path, host):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.putrequest("GET", path, skip_host=True)
            c.putheader("Host", host)
            c.endheaders()
            r = c.getresponse()
            body = r.read()
            c.close()
            return r.status, body
        self.assertEqual(get("/state", "evil.example:80")[0], 403)
        self.assertEqual(get("/", f"127.0.0.1:{port}")[0], 200)
        self.assertEqual(get("/nope", "localhost")[0], 404)
        status, body = get("/state", f"localhost:{port}")
        self.assertEqual(status, 200)
        self.assertIn("claude-code", json.loads(body)["agents"])


class HooksWriteEventsTest(unittest.TestCase):
    """The prod-bible hook commands append to the log of the repo they guard, and still decide the same."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        subprocess.run(["git", "init", "-q", self.d], check=True)
        self.repo = pb.Repo(self.d)
        self.addCleanup(self.repo.close)

    def run_hook(self, fn, payload):
        old, pb.sys.stdin = pb.sys.stdin, io.StringIO(json.dumps(payload))
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(fn(None, self.repo), 0)
            return buf.getvalue()
        finally:
            pb.sys.stdin = old

    def test_each_hook_logs(self):
        out = self.run_hook(pb.cmd_agy_hook, {"toolCall": {"name": "run_command", "args": {"CommandLine": "git push"}},
                                              "conversationId": "abc", "cwd": self.d})
        self.assertEqual(json.loads(out)["decision"], "deny")
        self.run_hook(pb.cmd_git_guard, {"tool_name": "Bash", "tool_input": {"command": "git status"},
                                         "session_id": "s1", "cwd": self.d})
        self.run_hook(pb.cmd_claude_hook, {"tool_name": "Write", "session_id": "s1",
                                           "tool_input": {"file_path": os.path.join(self.d, "a.py"), "content": "x"}})
        events = am.read_events(self.d)
        self.assertEqual([(e["agent"], e["tool"], e["decision"]) for e in events],
                         [("antigravity", "run_command", "deny"), ("claude-code", "Bash", "allow"),
                          ("claude-code", "Write", "allow")])
        self.assertEqual(events[2]["target"], "a.py")

    def test_payload_is_read_as_utf8(self):
        raw = json.dumps({"tool_input": {"command": "echo \u2026 caf\u00e9"}}, ensure_ascii=False).encode("utf-8")
        old, pb.sys.stdin = pb.sys.stdin, io.TextIOWrapper(io.BytesIO(raw), encoding="cp1252")  # Windows default
        try:
            self.assertEqual(pb.read_payload()["tool_input"]["command"], "echo \u2026 caf\u00e9")
        finally:
            pb.sys.stdin = old

    def test_logging_failure_does_not_change_the_decision(self):
        os.makedirs(os.path.join(self.d, "logs"))
        with open(os.path.join(self.d, "logs", "agents"), "w") as f:    # a file where the log folder should be
            f.write("x")
        out = self.run_hook(pb.cmd_agy_hook, {"toolCall": {"name": "run_command", "args": {"CommandLine": "git push"}}})
        self.assertEqual(json.loads(out)["decision"], "deny")


if __name__ == "__main__":
    unittest.main()
