"""Preflight: checks a range of commits before it is pushed, and logs the result by SHA.

Runs from the git pre-push hook (.githooks/pre-push), or by hand:

    python tools/preflight.py                  # check HEAD against origin's default branch
    python tools/preflight.py --base <ref> --head <ref>
    python tools/preflight.py --install        # point git at .githooks (once per clone)
    python tools/preflight.py --update-baseline

What it checks (commit contents only, never your uncommitted edits):
  1. Areas     - which areas the changed files belong to (tools/preflight_areas.json)
  2. Removals  - deleted files, removed functions/classes/test methods, edits to protected paths
  3. Tasks     - every env's task IDs and specs at base vs head: removed or changed tasks
  4. Secrets   - API keys or a .env file in the added lines
  5. Compile   - every changed .py file compiles
  6. Tests     - the tests for those areas, run in a clean checkout of the head commit;
                 only failures not in tools/preflight_baseline.json block the push

Blocked by 2, 3 or 6? If the change is intended:  PREFLIGHT_ACK=1 git push
(the log records that you acknowledged it). Secrets and compile errors cannot be acked.
Logs: logs/preflight/history.log (one line per run) and logs/preflight/<time>_<sha>.json.

Standard library only. Tests get CLOUDOPSBENCH_* from .env but never API keys, so no model calls.
"""

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AREAS_FILE = os.path.join(ROOT, "tools", "preflight_areas.json")
BASELINE_FILE = os.path.join(ROOT, "tools", "preflight_baseline.json")
FROZEN_REL = "tools/frozen_tests.json"
FROZEN_FILE = os.path.join(ROOT, *FROZEN_REL.split("/"))
LOG_DIR = os.path.join(ROOT, "logs", "preflight")
ZERO = "0" * 40
TEST_PATTERN = "*_test*.py"

SECRET_PATTERNS = {
    "openai-style key": r"\bsk-[A-Za-z0-9_\-]{20,}",
    "huggingface token": r"\bhf_[A-Za-z0-9]{20,}",
    "wandb key": r"\bwandb_v1_[A-Za-z0-9]{10,}",
    "github token": r"\bgh[pousr]_[A-Za-z0-9]{20,}",
    "aws key": r"\bAKIA[0-9A-Z]{16}\b",
    "assigned secret": r"(?i)(api_?key|secret|token|password)\w*\s*[:=]\s*[\"']?[A-Za-z0-9_\-\.]{24,}",
}
SECRET_FILES = (".env", "*.pem", "id_rsa", "id_ed25519", "*.key")

# Runs inside the head checkout: unittest results as JSON (argv[1] = "all" or module names).
TEST_RUNNER = r"""
import io, json, os, sys, unittest
sys.path.insert(0, os.path.abspath("tests"))
names = json.loads(sys.argv[1])
loader = unittest.TestLoader()
suite = (loader.discover("tests", pattern=sys.argv[3], top_level_dir="tests") if names == "all"
         else loader.loadTestsFromNames(names))
def ids(s):
    for t in s:
        yield from ids(t) if isinstance(t, unittest.TestSuite) else [t.id()]
collected = list(ids(suite))
res = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
bad = {t.id(): tb[-1500:] for t, tb in res.failures + res.errors}
json.dump({"run": res.testsRun, "skipped": len(res.skipped), "failed": bad, "ids": collected,
           "skipped_ids": [t.id() for t, _ in res.skipped]}, open(sys.argv[2], "w"))
"""

# Runs inside a checkout: {env: {"ok", "tasks": {task_id: spec hash}}}.
TASK_SNAPSHOT = r"""
import hashlib, json, sys
out = {}
try:
    from src.registry import get, names
    envs = names()
except Exception as e:
    json.dump({"_error": f"{type(e).__name__}: {e}"}, open(sys.argv[1], "w")); raise SystemExit
for name in envs:
    try:
        tasks = {}
        for t in get(name).tasks().load():
            blob = json.dumps(t.spec, sort_keys=True, default=repr).encode()
            tasks[t.id] = hashlib.sha256(blob).hexdigest()[:16]
        out[name] = {"ok": True, "tasks": tasks}
    except Exception as e:
        out[name] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
json.dump(out, open(sys.argv[1], "w"))
"""


# ---------------------------------------------------------------- git helpers

def git(*args, check=True):
    p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {p.stderr.strip()}")
    return p.stdout.strip()


def sha_exists(sha):
    return subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=ROOT,
                          capture_output=True).returncode == 0


def default_remote_branch():
    ref = git("rev-parse", "--abbrev-ref", "origin/HEAD", check=False)
    return ref if ref and ref != "origin/HEAD" else "origin/main"


def show(sha, path):
    p = subprocess.run(["git", "show", f"{sha}:{path}"], cwd=ROOT, capture_output=True)
    return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else None


class Checkout:
    """A throwaway `git worktree` of one commit, so checks never touch your working tree."""

    def __init__(self, sha):
        self.sha, self.path = sha, tempfile.mkdtemp(prefix=f"preflight-{sha[:7]}-")

    def __enter__(self):
        git("worktree", "add", "--detach", "--force", self.path, self.sha)
        return self.path

    def __exit__(self, *exc):
        git("worktree", "remove", "--force", self.path, check=False)
        shutil.rmtree(self.path, ignore_errors=True)
        git("worktree", "prune", check=False)


# ---------------------------------------------------------------- config

def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


SECRET_NAME = r"(?i)(api_?key|token|secret|password)"


def child_env():
    """Environment for child processes. From .env it takes only dataset settings: CLOUDOPSBENCH_*
    and every variable an area lists in needs_env (e.g. MIMO_CODE_ROOT). Never API keys."""
    # No GIT_*: a git hook exports GIT_DIR and GIT_WORK_TREE (see `git help githooks`), and a test that builds a
    # throwaway repo would then commit into the real one (it did, on 2026-12-19).
    env = {k: v for k, v in os.environ.items() if not re.search(SECRET_NAME, k) and not k.startswith("GIT_")}
    cfg = load_json(AREAS_FILE, {"areas": {}})
    wanted = {v for a in cfg["areas"].values() for v in a.get("needs_env", [])}
    env_file = os.path.join(ROOT, ".env")
    if os.path.exists(env_file):
        for line in open(env_file, encoding="utf-8"):
            key, sep, val = line.strip().partition("=")
            key = key.strip()
            if sep and (key.startswith("CLOUDOPSBENCH_") or key in wanted) and not re.search(SECRET_NAME, key):
                env.setdefault(key, val.strip().strip("\"'"))
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def glob_regex(pattern):
    """'*' stays inside one folder, '**' crosses folders, '?' is one character."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")


def match(path, patterns):
    return any(glob_regex(p).match(path) for p in patterns)


# ---------------------------------------------------------------- checks

def changed_files(base, head):
    """[(status, path, old_path)] from git diff --name-status."""
    out = []
    for line in git("diff", "--name-status", "-M", base, head).splitlines():
        parts = line.split("\t")
        status = parts[0][0]
        if status == "R":
            out.append(("R", parts[2], parts[1]))
        else:
            out.append((status, parts[1], parts[1]))
    return out


def classify(files, cfg):
    areas, unmatched = {}, []
    for status, path, _ in files:
        hits = [name for name, a in cfg["areas"].items() if match(path, a["paths"])]
        for name in hits:
            areas.setdefault(name, []).append(path)
        if not hits:
            unmatched.append(path)
    return areas, unmatched


def symbols(source):
    """Top-level functions/classes and methods: {"func", "Class", "Class.method"}."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        if isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    names.add(f"{node.name}.{sub.name}")
    return names


def removals(base, head, files, cfg):
    """Deleted files, removed symbols (unless they moved to another changed file), protected edits."""
    deleted = [p for s, p, _ in files if s == "D"]
    protected = [p for s, p, old in files if match(p, cfg["protected"]["paths"])
                 or match(old, cfg["protected"]["paths"])]
    head_syms = {}
    for s, path, _ in files:
        if path.endswith(".py") and s != "D":
            head_syms[path] = symbols(show(head, path) or "")
    everywhere = set().union(*head_syms.values()) if head_syms else set()
    removed, moved = [], []
    for s, path, old in files:
        if not old.endswith(".py") or s == "A":
            continue
        before = symbols(show(base, old) or "")
        after = head_syms.get(path, set())
        for name in sorted(before - after):
            (moved if name in everywhere else removed).append(f"{old}::{name}")
    return {"deleted_files": deleted, "removed_symbols": removed, "moved_symbols": moved,
            "protected_changed": protected}


def secrets(base, head, files):
    hits = []
    for s, path, _ in files:
        if s != "D" and match(os.path.basename(path), SECRET_FILES):
            hits.append(f"{path}: secret-like file is committed")
    current = None
    for line in git("diff", "-U0", base, head).splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("+") and current:
            for label, pat in SECRET_PATTERNS.items():
                if re.search(pat, line):
                    hits.append(f"{current}: {label} in an added line (value not logged)")
                    break
    return hits


def run_in(checkout, code, *args, timeout=1800):
    out = os.path.join(tempfile.mkdtemp(prefix="preflight-out-"), "out.json")
    p = subprocess.run([sys.executable, "-c", code, *args[:1], out, *args[1:]], cwd=checkout,
                       env=child_env(), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    result = load_json(out)
    if result is None:
        raise RuntimeError(f"child process failed:\n{(p.stderr or p.stdout)[-2000:]}")
    return result


def compile_errors(checkout, files):
    errs = []
    for s, path, _ in files:
        if s != "D" and path.endswith(".py"):
            try:
                with open(os.path.join(checkout, path), encoding="utf-8") as f:
                    compile(f.read(), path, "exec")
            except (SyntaxError, ValueError, UnicodeDecodeError) as e:
                errs.append(f"{path}: {type(e).__name__}: {e}")
    return errs


def task_snapshot(sha):
    with Checkout(sha) as path:
        return run_in(path, TASK_SNAPSHOT)


def task_diff(before, after):
    out = {"removed_envs": [], "removed_tasks": {}, "changed_tasks": {}, "added_tasks": {},
           "unreadable": {}}
    if "_error" in before or "_error" in after:
        out["unreadable"]["registry"] = before.get("_error") or after.get("_error")
        return out
    for env, b in before.items():
        a = after.get(env)
        if a is None:
            out["removed_envs"].append(env)
            continue
        if not (a["ok"] and b["ok"]):
            out["unreadable"][env] = a.get("error") or b.get("error")
            continue
        bt, at = b["tasks"], a["tasks"]
        if gone := sorted(set(bt) - set(at)):
            out["removed_tasks"][env] = gone
        if changed := sorted(t for t in set(bt) & set(at) if bt[t] != at[t]):
            out["changed_tasks"][env] = changed
        if new := sorted(set(at) - set(bt)):
            out["added_tasks"][env] = len(new)
    for env, a in after.items():
        if env not in before and a.get("ok"):
            out["added_tasks"][env] = len(a["tasks"])
    return out


def select_tests(checkout, areas, unmatched, cfg, files):
    """("all", why) or (sorted module names, why)."""
    if unmatched:
        return "all", f"files outside every area: {', '.join(unmatched[:5])}"
    for name in areas:
        if cfg["areas"][name]["tests"] == "all":
            return "all", f"area '{name}' runs the whole suite"
    modules = set()
    tests_dir = os.path.join(checkout, "tests")
    available = sorted(f for f in os.listdir(tests_dir) if f.endswith(".py")) if os.path.isdir(tests_dir) else []
    for name in areas:
        for pat in cfg["areas"][name]["tests"]:
            modules.update(f[:-3] for f in available if match(f"tests/{f}", [pat]))
    for s, path, _ in files:
        if s != "D" and path.startswith("tests/") and path.endswith(".py") and path.count("/") == 1:
            modules.add(os.path.basename(path)[:-3])
    return sorted(modules), "area test lists"


# ---------------------------------------------------------------- one run

def step(n, total, text):
    print(f"  [{n}/{total}] {text}", flush=True)


def check_range(base, head, label):
    cfg = load_json(AREAS_FILE)
    baseline = load_json(BASELINE_FILE, {"known_failures": {}})["known_failures"]
    started = time.time()
    report = {"label": label, "base": base, "head": head,
              "head_subject": git("log", "-1", "--format=%s", head),
              "commits": git("log", "--format=%h %s", f"{base}..{head}").splitlines()}
    print(f"\npreflight {label}: {base[:7]}..{head[:7]} ({len(report['commits'])} commit(s))")

    files = changed_files(base, head)
    report["files"] = [f"{s} {p}" + (f" (from {o})" if o != p else "") for s, p, o in files]
    if not files:
        print("  nothing changed")
        report.update(verdict="PASS", blockers=[], warnings=[], seconds=0)
        return report

    T = 7
    head_frozen = frozen_at(head)
    areas, unmatched = classify(files, cfg)
    report["areas"] = {k: len(v) for k, v in areas.items()}
    if unmatched:
        report["areas"]["(no area)"] = len(unmatched)
    step(1, T, "areas: " + ", ".join(f"{k} ({v} files)" for k, v in report["areas"].items()))

    blockers, ackable, warnings = [], [], []
    rem = removals(base, head, files, cfg)
    report["removals"] = rem
    for f in rem["deleted_files"]:
        ackable.append(f"deleted file: {f}")
    for s in rem["removed_symbols"]:
        ackable.append(f"removed code: {s}")
    for f in rem["protected_changed"]:
        ackable.append(f"protected path changed: {f}")
    for s in rem["moved_symbols"]:
        warnings.append(f"moved (still exists elsewhere): {s}")
    step(2, T, f"removals: {len(rem['deleted_files'])} deleted files, "
               f"{len(rem['removed_symbols'])} removed functions/classes, "
               f"{len(rem['protected_changed'])} protected edits")

    sec = secrets(base, head, files)
    report["secrets"] = sec
    blockers += [f"secret: {s}" for s in sec]
    step(3, T, f"secrets: {len(sec)} found")

    for name in areas:
        for var in cfg["areas"][name].get("needs_env", []):
            if not os.path.isdir(child_env().get(var, "")):
                warnings.append(f"area '{name}' needs {var} (set it in .env): its tests will fail")

    with Checkout(head) as checkout:
        comp = compile_errors(checkout, files)
        report["compile_errors"] = comp
        blockers += [f"does not compile: {c}" for c in comp]
        step(4, T, f"compile: {len(comp)} errors")

        try:
            td = task_diff(task_snapshot(base), run_in(checkout, TASK_SNAPSHOT))
        except Exception as e:
            td = {"unreadable": {"snapshot": str(e)[-500:]}}
        report["tasks"] = td
        for env in td.get("removed_envs", []):
            ackable.append(f"env removed from registry: {env}")
        for env, ids in td.get("removed_tasks", {}).items():
            ackable.append(f"{env}: {len(ids)} task(s) removed: {', '.join(ids[:10])}")
        for env, ids in td.get("changed_tasks", {}).items():
            ackable.append(f"{env}: {len(ids)} existing task spec(s) changed: {', '.join(ids[:10])}")
        for env, why in td.get("unreadable", {}).items():
            warnings.append(f"tasks not compared for {env}: {why}")
        added = td.get("added_tasks", {})
        step(5, T, "tasks: " + (", ".join(f"+{n} {e}" for e, n in added.items()) or "no new tasks")
             + f"; {sum(len(v) for v in td.get('removed_tasks', {}).values())} removed"
             + f", {sum(len(v) for v in td.get('changed_tasks', {}).values())} changed")

        selected, why = select_tests(checkout, areas, unmatched, cfg, files)
        if selected == []:
            report["tests"] = {"selected": [], "why": "no tests mapped to these areas"}
            step(6, T, "tests: none for these areas")
            if any(cfg["areas"][a]["tests"] for a in areas):
                warnings.append("areas list test globs but no test file matches them yet")
        else:
            step(6, T, f"tests: {'whole suite' if selected == 'all' else ', '.join(selected)} ({why}) ...")
            res = run_in(checkout, TEST_RUNNER, json.dumps(selected), TEST_PATTERN)
            new = {t: tb for t, tb in res["failed"].items() if t not in baseline}
            fixed = [t for t in baseline if selected == "all" and t not in res["failed"]]
            report["tests"] = {"selected": selected, "why": why, "run": res["run"],
                               "skipped": res["skipped"], "failed": sorted(res["failed"]),
                               "new_failures": new, "baseline_now_passing": fixed}
            print(f"        {res['run']} run, {res['skipped']} skipped, {len(res['failed'])} failed "
                  f"({len(new)} new, {len(res['failed']) - len(new)} already known)")
            ackable += [f"new test failure: {t}" for t in new if t not in head_frozen["tests"]]
            warnings += [f"known failure now passes (update the baseline): {t}" for t in fixed]
            hard, ack, due = frozen_run_problems(head_frozen, selected, res)
            blockers += hard
            ackable += ack
            report["tests"]["frozen_due"] = due

    hard, ack = frozen_file_problems(frozen_at(base), head_frozen, head)
    blockers += hard
    ackable += ack
    step(7, T, f"frozen tests: {len(head_frozen['tests'])} frozen, "
               f"{report.get('tests', {}).get('frozen_due', 0)} run here, {len(hard)} file problem(s)")

    acked = os.environ.get("PREFLIGHT_ACK") == "1"
    if blockers or (ackable and not acked):
        verdict = "BLOCK"
    elif ackable:
        verdict = "ACK"
    else:
        verdict = "PASS"
    report.update(verdict=verdict, blockers=blockers, needs_ack=ackable, acknowledged=acked and bool(ackable),
                  warnings=warnings, seconds=round(time.time() - started, 1))
    return report


# ---------------------------------------------------------------- output and log

def print_report(r):
    for title, items in (("BLOCKED (cannot be acked)", r.get("blockers", [])),
                         ("NEEDS YOUR OK", r.get("needs_ack", [])),
                         ("warnings", r.get("warnings", []))):
        if items:
            print(f"\n  {title}:")
            for item in items[:40]:
                print(f"    - {item}")
            if len(items) > 40:
                print(f"    ... {len(items) - 40} more in the log")
    for t, tb in list(r.get("tests", {}).get("new_failures", {}).items())[:3]:
        print(f"\n  --- {t} ---\n" + "\n".join("    " + l for l in tb.strip().splitlines()[-8:]))
    print(f"\n  verdict: {r['verdict']}  ({r.get('seconds', 0)}s)")
    if r["verdict"] == "BLOCK" and r.get("needs_ack") and not r.get("blockers"):
        print("  If every item above is intended:  PREFLIGHT_ACK=1 git push")


def write_log(r, hook):
    os.makedirs(LOG_DIR, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
    name = f"{stamp}_{r['head'][:7]}.json"
    r = {"time_utc": stamp, "hook": hook, "branch": git("rev-parse", "--abbrev-ref", "HEAD", check=False),
         "user": git("config", "user.name", check=False), **r}
    with open(os.path.join(LOG_DIR, name), "w", encoding="utf-8") as f:
        json.dump(r, f, indent=2)
    tests = r.get("tests", {})
    line = (f"{stamp}  {r['verdict']:<5} head={r['head'][:12]} base={r['base'][:12]} {r['label']}"
            f"  areas={','.join(r.get('areas', {})) or '-'}"
            f"  tests={tests.get('run', 0)}run/{len(tests.get('new_failures', {}))}new-fail"
            f"  needs_ok={len(r.get('needs_ack', []))}{'(acked)' if r.get('acknowledged') else ''}"
            f"  blockers={len(r.get('blockers', []))}  \"{r.get('head_subject', '')[:60]}\"  {name}\n")
    with open(os.path.join(LOG_DIR, "history.log"), "a", encoding="utf-8") as f:
        f.write(line)
    print(f"  log: logs/preflight/{name}")


# ---------------------------------------------------------------- entry points

def ranges_from_pre_push(stdin, remote_name):
    """git feeds '<local ref> <local sha> <remote ref> <remote sha>' per pushed ref."""
    out = []
    for line in stdin.splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        local_ref, local_sha, remote_ref, remote_sha = parts
        if local_sha == ZERO:
            continue                                     # deleting a remote branch: nothing to check
        if remote_sha == ZERO or not sha_exists(remote_sha):
            base = git("merge-base", local_sha, default_remote_branch(), check=False) or \
                   git("rev-list", "--max-parents=0", local_sha).splitlines()[0]
        else:
            base = remote_sha
        out.append((base, local_sha, f"{local_ref} -> {remote_name}/{remote_ref.split('refs/heads/')[-1]}"))
    return out



# ---------------------------------------------------------------- frozen tests

def frozen_at(sha):
    """The frozen-test manifest as committed at `sha` (empty if none)."""
    text = show(sha, FROZEN_REL)
    return json.loads(text) if text else {"tests": {}, "files": {}}


def frozen_file_problems(base_m, head_m, head):
    """(hard, ackable). A frozen test file must be byte-identical to its pinned blob."""
    hard, ack = [], []
    for path, blob in sorted(head_m["files"].items()):
        now = git("rev-parse", "-q", "--verify", f"{head}:{path}", check=False)
        if not now:
            hard.append(f"frozen test file deleted: {path}")
        elif now != blob:
            hard.append(f"frozen test file edited: {path}. Frozen tests are static: put new tests in a new "
                        f"file, or re-freeze on purpose (python tools/preflight.py --freeze) and commit it")
    gone = sorted(set(base_m["tests"]) - set(head_m["tests"]))
    if gone:
        ack.append(f"{len(gone)} test(s) taken out of the frozen set: {', '.join(gone[:8])}")
    refrozen = sorted(p for p, b in head_m["files"].items() if base_m["files"].get(p) not in (None, b))
    if refrozen:
        ack.append(f"frozen test file(s) changed and re-frozen: {', '.join(refrozen)}")
    return hard, ack


def frozen_run_problems(head_m, selected, res):
    """(hard, ackable, how many frozen tests were due) for one test run."""
    frozen = head_m["tests"]
    due = set(frozen) if selected == "all" else {t for t in frozen if t.split(".")[0] in selected}
    failed, ran, skipped = set(res["failed"]), set(res.get("ids", [])), set(res.get("skipped_ids", []))
    hard = [f"frozen test failed: {t}" for t in sorted(due & failed)]
    hard += [f"frozen test missing (not collected: deleted, renamed or its module broke): {t}"
             for t in sorted(due - ran)]
    ack = [f"frozen test skipped: {t}" for t in sorted(due & skipped - failed)]
    return hard, ack, len(due)


def freeze():
    """Freeze every test that passes at HEAD. Refuses if a test frozen before no longer passes."""
    head = git("rev-parse", "HEAD")
    if git("status", "--porcelain", "--", "tests", FROZEN_REL, check=False):
        raise SystemExit("tests/ or the frozen manifest has uncommitted changes: commit first, "
                         "freezing pins committed files")
    old = load_json(FROZEN_FILE, {"tests": {}, "files": {}})
    print(f"running the whole suite at {head[:7]} to freeze what passes ...", flush=True)
    with Checkout(head) as checkout:
        res = run_in(checkout, TEST_RUNNER, json.dumps("all"), TEST_PATTERN)
    hard, _, _ = frozen_run_problems(old, "all", res)
    if hard:
        raise SystemExit("cannot freeze: tests frozen before no longer pass:\n  " + "\n  ".join(hard[:20]))
    failed, skipped = set(res["failed"]), set(res["skipped_ids"])
    tests = {t: f"tests/{t.split('.')[0]}.py" for t in sorted(set(res["ids"]) - failed - skipped)}
    files = {p: git("rev-parse", f"{head}:{p}") for p in sorted(set(tests.values()))}
    data = {"_doc": "Frozen tests: they passed when frozen and must keep passing, unchanged. Preflight blocks a "
                    "push (no ACK) if one fails, goes missing, or its file changes without a re-freeze. "
                    "Freeze again with: python tools/preflight.py --freeze (releases do it for you).",
            "frozen_at": head[:12], "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "files": files, "tests": tests}
    with open(FROZEN_FILE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    added = sorted(set(tests) - set(old["tests"]))
    print(f"{len(tests)} tests frozen in {len(files)} files ({len(added)} newly frozen; "
          f"{len(failed)} failing and {len(skipped)} skipped left out). Commit {FROZEN_REL}.")
    return 0


def update_baseline():
    head = git("rev-parse", "HEAD")
    print(f"running the whole suite at {head[:7]} to record known failures ...")
    with Checkout(head) as checkout:
        res = run_in(checkout, TEST_RUNNER, json.dumps("all"), TEST_PATTERN)
    old = load_json(BASELINE_FILE, {"known_failures": {}})["known_failures"]
    data = {"_doc": load_json(BASELINE_FILE, {}).get("_doc", ""),
            "recorded_at": f"{head[:7]} ({time.strftime('%Y-%m-%d')})",
            "known_failures": {t: old.get(t, "recorded by --update-baseline") for t in sorted(res["failed"])}}
    with open(BASELINE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    gone = sorted(set(old) - set(res["failed"]))
    print(f"{len(res['failed'])} known failures recorded; {len(gone)} removed from the list: {gone}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hook", help=argparse.SUPPRESS)
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--freeze", action="store_true", help="freeze every test passing at HEAD")
    ap.add_argument("remote", nargs="*", help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.install:
        git("config", "core.hooksPath", ".githooks")
        print("installed: git now runs .githooks/pre-push before every push")
        return 0
    if args.update_baseline:
        update_baseline()
        return 0
    if args.freeze:
        return freeze()

    if args.hook == "pre-push":
        ranges = ranges_from_pre_push(sys.stdin.read(), args.remote[0] if args.remote else "origin")
    else:
        head = git("rev-parse", args.head)
        base = git("rev-parse", args.base) if args.base else git("merge-base", head, default_remote_branch())
        ranges = [(base, head, f"manual {args.head} vs {args.base or default_remote_branch()}")]

    ok = True
    for base, head, label in ranges:
        try:
            r = check_range(base, head, label)
        except Exception as e:                           # a broken check is reported, never silent
            r = {"label": label, "base": base, "head": head, "verdict": "BLOCK",
                 "blockers": [f"preflight itself failed: {type(e).__name__}: {e}"]}
        print_report(r)
        write_log(r, args.hook or "manual")
        ok = ok and r["verdict"] != "BLOCK"
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
