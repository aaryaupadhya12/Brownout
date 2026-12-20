"""The board's local server: who may write, what it accepts, and that a card move lands in the ledger.
Uses a temporary ledger and board file (BROWNOUT_LEDGER / BROWNOUT_BOARD); never the repo's."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def start_board(tmp, *extra):
    env = dict(os.environ, BROWNOUT_LEDGER=os.path.join(tmp, "ledger.jsonl"),
               BROWNOUT_BOARD=os.path.join(tmp, "board.json"), PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen([sys.executable, "-m", "tools.board", "--port", "0", "--no-open", *extra], cwd=ROOT,
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    line = proc.stdout.readline()
    if "http://" not in line:
        proc.kill()
        raise RuntimeError("board did not start: " + line + proc.stdout.read()[-2000:])
    url = line.split("http://", 1)[1].split()[0]
    return proc, "http://" + url.rstrip("/"), env


def request(url, body=None, token=None, host=None, ctype="application/json"):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET")
    if body is not None:
        req.add_header("Content-Type", ctype)
    if token:
        req.add_header("X-Board-Token", token)
    if host:
        req.add_header("Host", host)
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if r.headers.get_content_type() == "application/json" else raw)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


class BoardServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.proc, cls.url, cls.env = start_board(cls.tmp.name)
        status, page = request(cls.url + "/")
        cls.token = page.split('const TOKEN = "', 1)[1].split('"', 1)[0]

    @classmethod
    def tearDownClass(cls):
        cls.proc.kill()
        cls.proc.wait()
        cls.proc.stdout.close()
        cls.tmp.cleanup()

    def post(self, path, body, **kw):
        return request(self.url + path, body, token=kw.pop("token", self.token), **kw)

    def wait(self, job):
        status, out = request(f"{self.url}/api/job/{job}?wait=1")
        self.assertEqual(status, 200)
        return out

    def test_writes_need_the_page_token(self):
        self.assertEqual(self.post("/api/runs/scan", {}, token=None)[0], 403)
        self.assertEqual(self.post("/api/runs/scan", {}, token="wrong")[0], 403)

    def test_other_hosts_are_refused(self):          # DNS rebinding: a site pointing its name at 127.0.0.1
        self.assertEqual(request(self.url + "/api/state", host="evil.example")[0], 403)
        self.assertEqual(self.post("/api/order", {"column": "x", "ids": []}, host="evil.example")[0], 403)

    def test_only_json_posts(self):                  # an HTML form on another site cannot send JSON with a header
        self.assertEqual(self.post("/api/order", {"column": "x", "ids": []}, ctype="text/plain")[0], 415)

    def test_bad_input_is_refused_before_any_command_runs(self):
        self.assertEqual(self.post("/api/research/new", {"slug": "Bad Slug!"})[0], 400)
        self.assertEqual(self.post("/api/research/move", {"slug": "x", "status": "shipped"})[0], 400)
        self.assertEqual(self.post("/api/research/move", {"slug": "x", "status": "promoted"})[0], 400)
        self.assertEqual(self.post("/api/release/ship", {"version": "1.0"})[0], 400)
        self.assertEqual(self.post("/api/release/plan", {"version": "v1; rm -rf"})[0], 400)
        self.assertEqual(self.post("/api/env/snap", {"env": "no-such-env"})[0], 400)
        self.assertEqual(self.post("/api/nope", {})[0], 404)

    def test_plan_and_unplan_a_release(self):
        self.assertEqual(self.post("/api/release/plan", {"version": "7.0.0", "notes": "n"})[0], 200)
        self.assertIn("7.0.0", [p["version"] for p in request(self.url + "/api/state")[1]["planned"]])
        self.assertEqual(self.post("/api/release/unplan", {"version": "7.0.0"})[0], 200)
        self.assertNotIn("7.0.0", [p["version"] for p in request(self.url + "/api/state")[1]["planned"]])

    def test_research_card_moves_land_in_the_ledger(self):
        status, out = self.post("/api/research/new", {"slug": "server-test", "statement": "does it record?"})
        self.assertEqual(status, 200)
        self.assertEqual(self.wait(out["job"])["status"], "ok")
        self.assertEqual(self.post("/api/research/new", {"slug": "server-test"})[0], 400)   # no duplicates
        status, out = self.post("/api/research/move", {"slug": "server-test", "status": "done", "note": "yes"})
        self.assertEqual(self.wait(out["job"])["status"], "ok")
        state = request(self.url + "/api/state")[1]
        card = next(r for r in state["research"] if r["slug"] == "server-test")
        self.assertEqual((card["status"], card["updates"], card["statement"]), ("done", 2, "does it record?"))
        self.assertTrue(state["chain"]["ok"])
        with open(self.env["BROWNOUT_LEDGER"], encoding="utf-8") as f:     # the temp ledger, not the repo's
            self.assertEqual(sum(1 for _ in f), 2)

    def test_unknown_job(self):
        self.assertEqual(request(self.url + "/api/job/00000000")[0], 404)


if __name__ == "__main__":
    unittest.main()
