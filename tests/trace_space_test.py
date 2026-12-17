"""tools/trace_space.py: both trace formats become one ordered list of lane events, and the server stays local and
inside the runs folder.

Not shown here: the 3D page drawing in a real browser (its script was run against a stub canvas by hand).
"""

import http.client
import json
import os
import shutil
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from tools import trace_space as ts

HARBOR = {"task_id": "terminal-bench/x", "config": {"agent": "claude-code", "model": "m", "procedure": "brownout"},
          "calls": [{"tool": "bash", "args": {"command": "ls"}, "result": "a\nb", "is_error": False, "seconds": 2.0},
                    {"tool": "bash", "args": {"command": "false"}, "result": "boom", "is_error": True, "seconds": 1.0}],
          "agent": {"agent": "claude-code", "model": "m", "seconds": 12.0, "num_turns": 3, "cost_usd": 0.1,
                    "subtype": "success", "final_text": "done"},
          "final_state": {"verify": {"test_exit": 1, "test_timed_out": False}},
          "grader": {"reward": 0.0, "ok": True, "signals": {"procedure": "brownout"}}}
HARNESS = {"task_id": "t1", "model_id": "fake", "ended_by": "submit",
           "messages": [{"turn": 0, "kind": "system", "payload": {"role": "system", "content": "You are..."}},
                        {"turn": 0, "kind": "task", "payload": {"role": "user", "content": "What is 2+2?"}},
                        {"turn": 1, "kind": "assistant", "payload": {"role": "assistant", "content": "",
                         "tool_calls": [{"id": "c1", "function": {"name": "lookup", "arguments": "{\"q\": 1}"}}]}},
                        {"turn": 1, "kind": "tool_result", "payload": {"role": "tool", "tool_call_id": "c1",
                                                                      "content": "{\"output\": \"4\"}"}},
                        {"turn": 2, "kind": "assistant", "payload": {"role": "assistant", "content": "4"}}],
           "steps": [{"turn": 1, "tool": "lookup", "args": {"q": 1}, "observation": {}, "model_ms": 500, "tool_ms": 250}],
           "calls": [{"turn": 1, "latency_ms": 500}, {"turn": 2, "latency_ms": 300}],
           "errors": [{"where": "scorer", "type": "KeyError", "message": "x"}],
           "grader": {"reward": 1.0, "ok": False, "signals": {}, "rewards": {"exact": {"score": 1, "weight": 1}}}}


def lanes(ep):
    return [(ep["lanes"][e["lane"]], e["kind"]) for e in ep["events"]]


class NormalizeTest(unittest.TestCase):
    def test_harbor(self):
        ep = ts.normalize(HARBOR)
        self.assertEqual(lanes(ep), [("Task", "task"), ("Model", "decide"), ("Tools", "call"), ("Environment", "result"),
                                     ("Model", "decide"), ("Tools", "call"), ("Environment", "result"),
                                     ("Model", "final"), ("Verifier", "verify"), ("Verifier", "grader")])
        ev = ep["events"]
        self.assertEqual(ev[1]["dur"], 3.0)                # (12 s agent - 3 s in tools) spread over 3 gaps
        self.assertTrue(ev[6]["error"] and ev[8]["error"])  # failed call; tests exited 1
        self.assertEqual([e["i"] for e in ev], list(range(len(ev))))
        self.assertEqual((ep["meta"]["format"], ep["meta"]["reward"], ep["meta"]["turns"]), ("harbor", 0.0, 3))

    def test_harness(self):
        ep = ts.normalize(HARNESS)
        self.assertEqual(lanes(ep), [("Task", "system"), ("Task", "task"), ("Model", "assistant"), ("Tools", "call"),
                                     ("Environment", "result"), ("Model", "assistant"), ("Verifier", "error"),
                                     ("Verifier", "grader")])
        ev = ep["events"]
        self.assertEqual((ev[2]["dur"], ev[4]["dur"], ev[5]["dur"]), (0.5, 0.25, 0.3))
        self.assertIn("lookup", ev[3]["label"])
        self.assertTrue(ev[7]["error"])                     # grader.ok False is shown as an error, not reward 0
        self.assertIn("exact", ev[7]["text"])
        self.assertEqual(ep["meta"]["ended_by"], "submit")

    def test_long_text_is_clipped(self):
        t = json.loads(json.dumps(HARBOR))
        t["calls"][0]["result"] = "x" * (ts.MAX_TEXT + 50)
        text = ts.normalize(t)["events"][3]["text"]
        self.assertTrue(text.endswith("(50 more characters)"))


class RunsTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.runs = os.path.join(self.d, "runs")
        os.makedirs(os.path.join(self.runs, "harbor", "a"))
        with open(os.path.join(self.runs, "harbor", "a", "ep.json"), "w") as f:
            json.dump(HARBOR, f)
        with open(os.path.join(self.runs, "harbor", "a", "broken.json"), "w") as f:
            f.write("{not json")
        with open(os.path.join(self.d, "secret.json"), "w") as f:
            f.write("{}")

    def test_list_and_paths(self):
        listed = {r["name"]: r for r in ts.list_runs(self.runs)}
        self.assertEqual(listed["ep.json"]["reward"], 0.0)
        self.assertTrue(listed["broken.json"]["unreadable"])
        self.assertTrue(ts.safe_path(self.runs, "harbor/a/ep.json"))
        for bad in ["../secret.json", "harbor/../../secret.json", os.path.join(self.d, "secret.json"), "harbor/a", ""]:
            self.assertIsNone(ts.safe_path(self.runs, bad), bad)

    def test_server(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), ts.make_handler(self.runs))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]

        def get(path, host="127.0.0.1"):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.putrequest("GET", path, skip_host=True)
            c.putheader("Host", host)
            c.endheaders()
            r = c.getresponse()
            body = r.read()
            c.close()
            return r.status, body
        self.assertEqual(get("/runs", "evil.example")[0], 403)
        self.assertEqual(get("/")[0], 200)
        self.assertEqual(len(json.loads(get("/runs")[1])), 2)
        status, body = get("/episode?path=harbor/a/ep.json")
        self.assertEqual((status, json.loads(body)["meta"]["task"]), (200, "terminal-bench/x"))
        self.assertEqual(get("/episode?path=../secret.json")[0], 404)
        self.assertEqual(get("/episode?path=harbor/a/broken.json")[0], 422)


if __name__ == "__main__":
    unittest.main()
