"""The Brownout board: drag-and-drop releases, research and envs in the browser, written to the ledger.

    python -m tools.board [--port 8765] [--no-open]      # or: brownout board

A small local server (standard library, 127.0.0.1 only) serves tools/board.html. Every change you make
on the board runs the same command as the terminal (python -m tools.versions ...), so the board and
`brownout track` always agree and every record lands in versions/ledger.jsonl with its SHA:

    research card moved to a column   -> research <slug> --status <column>
    planned release dropped on Released -> release <x.y.z> (clean tree + preflight, tags v<x.y.z>)
    env dropped on Checked            -> snap <env> (runs its checks; recorded only if they pass)
    "scan runs"                       -> scan runs (logs trajectories not logged yet; never edits them)

Only planned releases and card order are board-only; they live in versions/board.json.
The page needs a per-session token for every change, and the server answers only 127.0.0.1/localhost,
so other websites open in the browser cannot write to the ledger.
"""

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools import versions  # noqa: E402

PAGE = os.path.join(ROOT, "tools", "board.html")
SELFTEST = os.path.join(ROOT, "tests", "board_selftest.js")      # served only with --selftest (tests/board_ui_test.py)
BOARD = os.environ.get("BROWNOUT_BOARD") or os.path.join(ROOT, "versions", "board.json")   # tests override it
TOKEN = secrets.token_urlsafe(24)
WRITE_LOCK = threading.Lock()          # one ledger writer at a time
JOBS, JOBS_LOCK = {}, threading.Lock()
INDEX_CACHE = {"at": 0, "value": None}
OPTIONS = {"selftest": False}


def load_board():
    if os.path.exists(BOARD):
        return json.load(open(BOARD, encoding="utf-8"))
    return {"planned": [], "order": {}}


def save_board(board):
    os.makedirs(os.path.dirname(BOARD), exist_ok=True)
    with open(BOARD, "w", encoding="utf-8", newline="\n") as f:
        json.dump(board, f, indent=2, sort_keys=True)
        f.write("\n")


def env_index(refresh=False):
    if refresh or INDEX_CACHE["value"] is None or time.time() - INDEX_CACHE["at"] > 300:
        INDEX_CACHE["value"], INDEX_CACHE["at"] = versions.env_index(), time.time()
    return INDEX_CACHE["value"]


# ---------------------------------------------------------------- state for the page

def state():
    items = versions.entries()
    problems = versions.verify()
    board = load_board()
    head = {"sha": versions.git("rev-parse", "HEAD"), "branch": versions.git("branch", "--show-current"),
            "dirty": [l[3:] for l in versions.git("status", "--porcelain").splitlines()
                      if not l[3:].startswith(("logs/", "versions/"))]}

    released = [{"id": e["id"], "tag": e["tag"], "sha": e["snapshot"]["git"]["sha"], "time": e["time"],
                 "notes": e["notes"], "seq": e["seq"],
                 "changed": e.get("since_last", {}).get("components", [])} for e in items if e["kind"] == "public"]
    released_ids = {r["id"] for r in released}
    planned = [p for p in board["planned"] if p["version"] not in released_ids]

    research = []
    for slug, ups in versions.research_threads(items).items():
        last = ups[-1]
        research.append({"slug": slug, "status": last["status"], "statement": ups[0]["notes"],
                         "note": last["notes"] if len(ups) > 1 else "", "updates": len(ups),
                         "sha": last["snapshot"]["git"]["sha"], "dirty": last["snapshot"]["git"]["dirty"],
                         "time": last["time"], "based_on": last.get("based_on", ""), "into": last.get("into", ""),
                         "history": [{"status": u["status"], "notes": u["notes"], "time": u["time"],
                                      "sha": u["snapshot"]["git"]["sha"]} for u in ups]})

    envs = []
    try:
        index = env_index()
        index_error = ""
    except SystemExit as e:
        index, index_error = {}, str(e)
    for name, info in index.items():
        snaps = [e for e in items if e["kind"] == "env" and e["id"] == name]
        tree, dirty = versions.folder_state(info["folder"]) if info["folder"] else ("", [])
        last = snaps[-1] if snaps else None
        column = "unchecked" if not last else "checked" if last["tree"] == tree and not dirty else "changed"
        runs = [{"id": e["id"], "n": e["n"], "mean": e["mean_reward"], "model": e["model"], "time": e["time"],
                 "commit": e["code"]["commit"], "dirty": e["code"]["dirty"], "errors": e["n_error"],
                 "source": e["source"], "tasks": e["tasks"], "folder": e["folder"]}
                for e in items if e["kind"] == "run" and name in e["env"].split(" | ")]
        envs.append({"name": name, "folder": info["folder"], "verifier": info.get("verifier"),
                     "version": info.get("version"), "tree": tree, "dirty": dirty, "column": column,
                     "last": last and {"seq": last["seq"], "time": last["time"], "tree": last["tree"],
                                       "sha": last["snapshot"]["git"]["sha"],
                                       "known": len(last["checks"].get("known_failures") or []),
                                       "kind": last["checks"].get("kind")},
                     "snaps": len(snaps), "runs": runs[::-1]})
    with JOBS_LOCK:
        jobs = [dict(id=k, **{x: v[x] for x in ("title", "status", "started")}) for k, v in JOBS.items()]
    return {"head": head, "chain": {"ok": not problems, "problems": problems, "entries": len(items)},
            "released": released[::-1], "planned": planned, "research": research, "envs": envs,
            "index_error": index_error, "order": board.get("order", {}), "jobs": jobs[-10:]}


# ---------------------------------------------------------------- jobs (the same commands as the terminal)

def start_job(title, args, env_extra=None, then=None):
    job_id = secrets.token_hex(4)
    with JOBS_LOCK:
        JOBS[job_id] = {"title": title, "status": "running", "started": time.time(), "log": ""}

    def work():
        with WRITE_LOCK:
            env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", **(env_extra or {}))
            proc = subprocess.Popen([sys.executable, "-m", "tools.versions", *args], cwd=ROOT, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                    encoding="utf-8", errors="replace")
            for line in proc.stdout:
                with JOBS_LOCK:
                    JOBS[job_id]["log"] += line
            code = proc.wait()
        if code == 0 and then:
            then()
        with JOBS_LOCK:
            JOBS[job_id]["status"] = "ok" if code == 0 else "failed"
            JOBS[job_id]["code"] = code
        INDEX_CACHE["at"] = 0

    threading.Thread(target=work, daemon=True).start()
    return job_id


SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,60}")
SEMVER = re.compile(r"\d+\.\d+\.\d+")


def text(value, limit=2000):
    return str(value or "").strip()[:limit]


def act(path, body):
    """Handle one POST. Returns (status code, JSON-able reply)."""
    if path == "/api/research/new":
        slug = text(body.get("slug"), 61)
        if not SLUG.fullmatch(slug):
            return 400, {"error": "slug: lowercase letters, digits and hyphens"}
        if slug in versions.research_threads(versions.entries()):
            return 400, {"error": f"{slug} exists: move its card instead"}
        return 200, {"job": start_job(f"research {slug}", ["research", slug, "-m", text(body.get("statement"))])}

    if path == "/api/research/move":
        slug, status = text(body.get("slug"), 61), text(body.get("status"), 20)
        if not SLUG.fullmatch(slug) or status not in versions.STATUSES:
            return 400, {"error": "bad slug or status"}
        args = ["research", slug, "--status", status, "-m", text(body.get("note"))]
        if status == "promoted":
            into = text(body.get("into"), 20)
            if not SEMVER.fullmatch(into):
                return 400, {"error": "promoted needs the release it went into (x.y.z)"}
            args += ["--into", into]
        return 200, {"job": start_job(f"research {slug} -> {status}", args)}

    if path == "/api/release/plan":
        version = text(body.get("version"), 20)
        if not SEMVER.fullmatch(version):
            return 400, {"error": "version: x.y.z"}
        board = load_board()
        board["planned"] = [p for p in board["planned"] if p["version"] != version]
        board["planned"].append({"version": version, "notes": text(body.get("notes"))})
        save_board(board)
        return 200, {"ok": True}

    if path == "/api/release/unplan":
        board = load_board()
        board["planned"] = [p for p in board["planned"] if p["version"] != text(body.get("version"), 20)]
        save_board(board)
        return 200, {"ok": True}

    if path == "/api/release/ship":
        version = text(body.get("version"), 20)
        if not SEMVER.fullmatch(version):
            return 400, {"error": "version: x.y.z"}
        extra = {"PREFLIGHT_ACK": "1"} if body.get("ack") is True else None
        return 200, {"job": start_job(f"release {version}", ["release", version, "-m", text(body.get("notes"))],
                                      env_extra=extra)}

    if path == "/api/env/snap":
        name = text(body.get("env"), 80)
        if name not in env_index():
            return 400, {"error": f"unknown env {name}"}
        return 200, {"job": start_job(f"snap {name}", ["snap", name])}

    if path == "/api/runs/scan":
        return 200, {"job": start_job("scan runs/", ["scan", "runs"])}

    if path == "/api/order":
        column = text(body.get("column"), 40)
        ids = [text(i, 80) for i in (body.get("ids") or [])][:500]
        board = load_board()
        board.setdefault("order", {})[column] = ids
        save_board(board)
        return 200, {"ok": True}

    return 404, {"error": "unknown action"}


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "BrownoutBoard"

    def log_message(self, fmt, *args):            # quiet: the terminal shows jobs, not every poll
        pass

    def allowed_host(self):
        host = self.headers.get("Host", "")
        port = self.server.server_address[1]
        return host in (f"127.0.0.1:{port}", f"localhost:{port}")

    def reply(self, code, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.allowed_host():
            return self.reply(403, {"error": "host"})
        if self.path == "/":
            page = open(PAGE, encoding="utf-8").read().replace("__TOKEN__", TOKEN)
            if OPTIONS["selftest"]:
                page = page.replace("<!--SELFTEST-->", '<script src="/selftest.js"></script>')
            return self.reply(200, page.encode("utf-8"), "text/html")
        if self.path == "/selftest.js" and OPTIONS["selftest"]:
            return self.reply(200, open(SELFTEST, encoding="utf-8").read().encode("utf-8"), "text/javascript")
        if self.path == "/api/state":
            try:
                return self.reply(200, state())
            except Exception as e:                          # show it on the page, keep serving
                return self.reply(500, {"error": f"{type(e).__name__}: {e}"})
        m = re.fullmatch(r"/api/job/([0-9a-f]{8})(\?wait=1)?", self.path)
        if m:
            deadline = time.time() + (120 if m.group(2) else 0)      # ?wait=1: answer when the job ends
            while time.time() < deadline and JOBS.get(m.group(1), {}).get("status") == "running":
                time.sleep(0.2)
            with JOBS_LOCK:
                job = JOBS.get(m.group(1))
                return self.reply(200, dict(job)) if job else self.reply(404, {"error": "no such job"})
        return self.reply(404, {"error": "not found"})

    def do_POST(self):
        if not self.allowed_host() or self.headers.get("X-Board-Token") != TOKEN:
            return self.reply(403, {"error": "forbidden"})
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.reply(415, {"error": "json only"})
        length = min(int(self.headers.get("Content-Length") or 0), 100_000)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self.reply(400, {"error": "bad json"})
        code, out = act(self.path, body if isinstance(body, dict) else {})
        if "job" in out:
            print(f"  job {out['job']}: {JOBS[out['job']]['title']}", flush=True)
        return self.reply(code, out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--selftest", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    OPTIONS["selftest"] = args.selftest
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)       # port busy: take any free one
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"  Brownout board: {url}   (Ctrl+C to stop)", flush=True)
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  board stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
