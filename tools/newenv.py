"""Build a new env stage by stage, check each stage through the real harness, log it by SHA.

Driven by the /create-environment command (.claude/skills/create-environment/SKILL.md),
or by hand:

    python -m tools.newenv new <name> --dataset <git-url-or-folder> [--family SystemEnv]
    python -m tools.newenv status <name>              # the build board
    python -m tools.newenv check <name> [stage ...]   # run checks; a passing stage is marked done
    python -m tools.newenv enable <name> harbor|swarm|sandbox|modal [--set key=value ...]

Stages, in order (optional ones are 'off' until enabled):
    dataset   the source is fetched and pinned to a commit SHA
    tasks     load() is deterministic, IDs unique, specs JSON-able, max_steps set
    env       reset/step/tool_schema/snapshot/close keep the contract; the first message hides the answer
    reward    gold / alt / wrong / empty scripts (smoke.py) run through run_episode: right ones high,
              wrong ones low, grading deterministic, verifier reads only (task, trace)
    harbor    (optional) exported Harbor task folders have the required layout
    swarm     (optional) the env has an audit Target; gold out-scores the floor
    sandbox   (optional) the sandbox backend exists and its offline contract test is present
    modal     (optional) the Modal files compile and hold no secrets
    preflight the env has a preflight area and a generated test file

State: <env folder>/BUILD.json (stage -> status, git SHA, folder hash, time).
Log:   logs/newenv/<name>.log, one line per check run.
A stage whose files changed after it passed shows as STALE until it is checked again.
Offline only: no model calls, no sandbox or Modal calls.
"""

import argparse
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENVS = os.path.join(ROOT, "src", "envs")
TEMPLATE = os.path.join(ENVS, "_template")
AREAS_FILE = os.path.join(ROOT, "tools", "preflight_areas.json")
LOG_DIR = os.path.join(ROOT, "logs", "newenv")

STAGES = ["dataset", "tasks", "env", "reward", "harbor", "swarm", "sandbox", "modal", "preflight"]
OPTIONAL = {"harbor", "swarm", "sandbox", "modal"}


# ---------------------------------------------------------------- names and paths

def names_for(name):
    """'mimo-code' -> ('mimo-code', 'mimo_code', 'MimoCode')."""
    if not re.fullmatch(r"[a-z][a-z0-9-]*", name):
        raise SystemExit(f"env name {name!r}: use lowercase letters, digits and hyphens, e.g. mimo-code")
    pkg = name.replace("-", "_")
    return name, pkg, "".join(p.capitalize() for p in pkg.split("_"))


def find_env_dir(name):
    _, pkg, _ = names_for(name)
    for folder, subdirs, files in os.walk(ENVS):
        subdirs[:] = [d for d in subdirs if not d.startswith(("_", "."))]
        if os.path.basename(folder) == pkg and "BUILD.json" in files:
            return folder
    raise SystemExit(f"no env {name!r} with a BUILD.json under src/envs (create it with: new {name})")


def rel(path):
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


def module_of(env_dir):
    return ".".join(os.path.relpath(env_dir, ROOT).split(os.sep))


def git(*args):
    p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else ""


def folder_hash(env_dir):
    """Content hash of the env folder (BUILD.json and caches excluded)."""
    h = hashlib.sha256()
    for folder, subdirs, files in os.walk(env_dir):
        subdirs[:] = sorted(d for d in subdirs if d != "__pycache__")
        for f in sorted(files):
            if f == "BUILD.json" or f.endswith(".pyc"):
                continue
            path = os.path.join(folder, f)
            h.update(os.path.relpath(path, env_dir).replace(os.sep, "/").encode())
            with open(path, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()[:16]


def load_build(env_dir):
    with open(os.path.join(env_dir, "BUILD.json"), encoding="utf-8") as f:
        return json.load(f)


def save_build(env_dir, build):
    with open(os.path.join(env_dir, "BUILD.json"), "w", encoding="utf-8") as f:
        json.dump(build, f, indent=2)
        f.write("\n")


# ---------------------------------------------------------------- animation

class Spinner:
    """'  | reward: running gold on task-3' while a check runs; silent when not a terminal."""
    FRAMES = "|/-\\"

    def __init__(self):
        self.text, self._stop, self._thread = "", threading.Event(), None
        self.live = sys.stdout.isatty()

    def update(self, text):
        self.text = text
        if not self.live:
            return
        if self._thread is None:
            self._thread = threading.Thread(target=self._spin, daemon=True)
            self._thread.start()

    def _spin(self):
        i = 0
        while not self._stop.is_set():
            sys.stdout.write(f"\r  {self.FRAMES[i % 4]} {self.text[:90]:<90}")
            sys.stdout.flush()
            i += 1
            time.sleep(0.1)

    def done(self):
        if self._thread:
            self._stop.set()
            self._thread.join()
            sys.stdout.write("\r" + " " * 96 + "\r")
            self._stop, self._thread = threading.Event(), None


SPIN = Spinner()
MARK = {"done": "[ OK ]", "fail": "[FAIL]", "todo": "[    ]", "off": "[ -- ]", "stale": "[STALE]"}


def stage_state(build, stage, current_hash):
    s = build["stages"].get(stage, {})
    status = s.get("status", "off" if stage in OPTIONAL else "todo")
    if status == "done" and s.get("folder_hash") not in (None, current_hash) and stage != "dataset":
        return "stale", s
    return status, s


def board(name):
    env_dir = find_env_dir(name)
    build, h = load_build(env_dir), folder_hash(env_dir)
    done = sum(1 for st in STAGES if stage_state(build, st, h)[0] == "done")
    active = sum(1 for st in STAGES if stage_state(build, st, h)[0] != "off")
    bar = "#" * done + "." * (active - done)
    print(f"\n  {name}   [{bar}] {done}/{active}   {rel(env_dir)}   folder {h}")
    for st in STAGES:
        status, s = stage_state(build, st, h)
        extra = f"  @ {s['git_sha'][:7]} {s.get('time', '')}" if s.get("git_sha") else ""
        if status == "fail":
            extra += f"  {s.get('why', '')[:70]}"
        print(f"  {MARK[status]:<7} {st:<10}{extra}")
    nxt = next((st for st in STAGES if stage_state(build, st, h)[0] in ("todo", "fail", "stale")), None)
    print(f"\n  next: {nxt}" if nxt else "\n  all active stages done")
    return nxt


# ---------------------------------------------------------------- scaffold

SMOKE = '''"""Scripted runs that `python -m tools.newenv check {name} reward` replays through the real
harness (run_episode + FakeModel). Each function takes a Task and returns a FakeModel script:
a list of replies, one per turn.

    gold   the obvious correct solution        -> must score >= high (BUILD.json smoke.high)
    alt    a DIFFERENT correct solution        -> must score high too: the grader is not too narrow
    wrong  a plausible wrong solution          -> must score <= low
    (the checker also runs "empty": submit at once, no work. It must score <= low.)

Build answers from task.spec here: this file is test code, the agent never sees it.
"""

from {dots}fake_model import call, scripted


def gold(task):
    return [scripted(call("c1", "submit", {{}}))]     # TODO: the obvious correct solution


def alt(task):
    return [scripted(call("c1", "submit", {{}}))]     # TODO: another correct route


def wrong(task):
    return [scripted(call("c1", "submit", {{}}))]     # TODO: a plausible wrong answer
'''

TEST_FILE = '''"""Generated by tools/newenv.py: {name} checked through the real harness (offline, FakeModel).
Each test re-runs one build stage. A stage that is not enabled or not reached yet is skipped.
Edit the env, not this file; regenerate with: python -m tools.newenv new {name} --regen-test
"""

import unittest

from tools.newenv import run_stage_for_test


class {cls}BuildTest(unittest.TestCase):
{methods}

if __name__ == "__main__":
    unittest.main()
'''

TEST_METHOD = '''    def test_{stage}(self):
        run_stage_for_test(self, "{name}", "{stage}")
'''


def fix_imports(source, depth):
    """The template sits one folder below src/envs ('from ...x'); add one dot per extra level."""
    return re.sub(r"^from \.\.\.(?=\w)", "from " + "." * (2 + depth), source, flags=re.M)


def scaffold(name, family, dataset, envs_root=ENVS, regen_test_only=False, tests_dir=None):
    name, pkg, cls = names_for(name)
    env_dir = os.path.join(envs_root, *([family] if family else []), pkg)
    depth = 1 + (1 if family else 0)
    test_path = os.path.join(tests_dir or os.path.join(ROOT, "tests"), f"{pkg}_env_test.py")
    if not regen_test_only:
        if os.path.exists(env_dir):
            raise SystemExit(f"{rel(env_dir)} already exists: nothing overwritten")
        os.makedirs(env_dir)
        for f in ("__init__.py", "env.py", "tasks.py", "verifier.py"):
            with open(os.path.join(TEMPLATE, f), encoding="utf-8") as fh:
                src = fix_imports(fh.read(), depth)
            src = src.replace("Template", cls).replace('"template"', f'"{name}"')
            if f == "__init__.py":
                src = re.sub(r'^""".*?"""\n', f'"""{name}: built with /create-environment. See BUILD.json for its stages."""\n',
                             src, count=1, flags=re.S)
            with open(os.path.join(env_dir, f), "w", encoding="utf-8") as fh:
                fh.write(src)
        with open(os.path.join(env_dir, "smoke.py"), "w", encoding="utf-8") as fh:
            fh.write(SMOKE.format(name=name, dots="." * (2 + depth)))
        with open(os.path.join(env_dir, "DATASET.md"), "w", encoding="utf-8") as fh:
            fh.write(f"# {name}: dataset notes\n\nSource: {dataset}\n\nTODO (filled in during the dataset stage): "
                     "fields, the answer field(s), size, license, anything the agent must never see.\n")
        build = {
            "name": name, "package": pkg, "created": time.strftime("%Y-%m-%d"),
            "dataset": {"source": dataset, "root_env_var": f"{pkg.upper()}_ROOT",
                        "default_root": f"data/{pkg}", "commit": None},
            "answer_keys": [],
            "smoke": {"high": 0.9, "low": 0.1, "tasks": 5, "submit_tool": "submit"},
            "harbor": {"enabled": False, "export_dir": f"data/{pkg}-harbor"},
            "swarm": {"enabled": False},
            "sandbox": {"enabled": False, "backend": None},
            "modal": {"enabled": False, "files": []},
            "stages": {},
        }
        save_build(env_dir, build)
    methods = "\n".join(TEST_METHOD.format(stage=s, name=name) for s in STAGES if s != "preflight")
    with open(test_path, "w", encoding="utf-8") as fh:
        fh.write(TEST_FILE.format(name=name, cls=cls, methods=methods))
    return env_dir, test_path


def fetch_dataset(name, source, env_dir):
    """Clone a git URL into data/<pkg> (git-ignored) or use a local folder; pin its commit."""
    build = load_build(env_dir)
    root = source
    if re.match(r"^(https?://|git@)", source):
        root = os.path.join(ROOT, build["dataset"]["default_root"])
        if not os.path.exists(root):
            print(f"  cloning {source} -> {rel(root)} (data only: nothing from it is executed)")
            subprocess.run(["git", "clone", "--depth", "1", source, root], check=True)
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise SystemExit(f"dataset folder not found: {root}")
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True)
    build["dataset"].update(path=root, commit=commit.stdout.strip() if commit.returncode == 0 else None)
    save_build(env_dir, build)
    set_env_var(build["dataset"]["root_env_var"], root.replace(os.sep, "/"))
    return root


def set_env_var(key, value):
    """Add KEY=value to .env (git-ignored) unless the key is already there."""
    path = os.path.join(ROOT, ".env")
    lines = open(path, encoding="utf-8").read().splitlines() if os.path.exists(path) else []
    if any(l.split("=", 1)[0].strip() == key for l in lines):
        return
    with open(path, "a", encoding="utf-8") as f:
        f.write(f'\n{key}="{value}"\n')
    os.environ.setdefault(key, value)


def add_preflight_area(name, env_dir, needs_env):
    _, pkg, _ = names_for(name)
    with open(AREAS_FILE, encoding="utf-8") as f:
        cfg = json.load(f)
    if name in cfg["areas"]:
        return False
    areas = {k: v for k, v in cfg["areas"].items() if k != "core"}
    areas[name] = {"paths": [rel(env_dir) + "/**", f"data/{pkg}*/**", f"tests/{pkg}_*"],
                   "tests": [f"tests/{pkg}_*.py"], "needs_env": needs_env}
    areas["core"] = cfg["areas"]["core"]
    cfg["areas"] = areas
    with open(AREAS_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")
    return True


# ---------------------------------------------------------------- stage checks
# Each returns (problems, warnings, facts). No problems = the stage passes.

def load_env(name):
    from src.providers import load_env_file
    load_env_file()
    from src.registry import get, names
    if name not in names():
        raise CheckError(f"env {name!r} is not registered (registry has: {', '.join(names())})")
    return get(name)


class CheckError(Exception):
    pass


def leaves(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from leaves(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from leaves(v)
    elif value is not None:
        yield str(value)


def answer_strings(build, task):
    out = set()
    for key in build["answer_keys"]:
        out.update(s for s in leaves(task.spec.get(key)) if len(s) >= 4)
    return out


def check_dataset(name, build, env_dir):
    d = build["dataset"]
    root = os.environ.get(d["root_env_var"]) or d.get("path") or os.path.join(ROOT, d["default_root"])
    if not os.path.isdir(root):
        return [f"dataset folder missing: {root} (set {d['root_env_var']} in .env)"], [], {}
    warn = [] if d.get("commit") else ["dataset is not a git checkout: no commit SHA pinned"]
    if d.get("commit"):
        now = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()
        if now and now != d["commit"]:
            return [f"dataset moved: pinned {d['commit'][:12]}, checkout is at {now[:12]} "
                    f"(git -C {root} checkout {d['commit'][:12]}, or re-pin on purpose)"], [], {}
    notes = open(os.path.join(env_dir, "DATASET.md"), encoding="utf-8").read()
    if "TODO" in notes:
        return ["DATASET.md still has TODO: write down fields, answer fields, size, license"], warn, {}
    if not build["answer_keys"]:
        return ["BUILD.json answer_keys is empty: name the task.spec keys that hold the answer"], warn, {}
    return [], warn, {"root": root, "commit": d.get("commit")}


def check_tasks(name, build, env_dir):
    spec = load_env(name)
    first = [t.id for t in spec.tasks().load()]
    second = [t.id for t in spec.tasks().load()]
    tasks = list(spec.tasks().load())
    probs = []
    if not first:
        probs.append("load() yields no tasks")
    if first != second:
        probs.append("load() order differs between two calls: make it deterministic (sort)")
    dupes = sorted({i for i in first if first.count(i) > 1})
    if dupes:
        probs.append(f"duplicate task ids: {dupes[:5]}")
    for t in tasks:
        try:
            json.dumps(t.spec)
        except TypeError as e:
            probs.append(f"{t.id}: spec is not JSON: {e}")
            break
        if "max_steps" not in t.spec:
            probs.append(f"{t.id}: spec has no max_steps")
            break
        missing = [k for k in build["answer_keys"] if k not in t.spec]
        if missing:
            probs.append(f"{t.id}: answer_keys {missing} not in spec")
            break
    return probs, [], {"tasks": len(first)}


def sample(tasks, n):
    if len(tasks) <= n:
        return tasks
    step = len(tasks) / n
    return [tasks[int(i * step)] for i in range(n)]        # spread over the set, deterministic


def check_env(name, build, env_dir):
    spec = load_env(name)
    tasks = sample(list(spec.tasks().load()), build["smoke"]["tasks"])
    probs, warns = [], []
    for t in tasks:
        SPIN.update(f"env: reset/step/snapshot on {t.id}")
        env = spec.env()
        try:
            first = env.reset(t)
            if not isinstance(first, str) or not first.strip():
                probs.append(f"{t.id}: reset() must return the opening message (non-empty str)")
            leaked = [a for a in answer_strings(build, t) if a in (first or "")]
            if leaked:
                probs.append(f"{t.id}: the opening message contains the answer: {leaked[:3]}")
            schema = env.tool_schema()
            tools = [s.get("function", {}).get("name") for s in schema]
            if build["smoke"]["submit_tool"] not in tools:
                probs.append(f"tool_schema has no {build['smoke']['submit_tool']!r} tool (has {tools})")
            if not getattr(env, "system_prompt", ""):
                probs.append("env.system_prompt is empty")
            out = env.step("__no_such_tool__", {})
            if not (isinstance(out, dict) and "error" in out):
                probs.append("an unknown tool must return {'error': ...}, not raise or succeed")
            snap = env.snapshot()
            json.dumps(snap)
        except Exception as e:
            probs.append(f"{t.id}: {type(e).__name__}: {e}")
        finally:
            try:
                env.close()
            except Exception as e:
                probs.append(f"{t.id}: close() raised {type(e).__name__}: {e}")
        if probs:
            break
    return probs, warns, {"tasks_checked": len(tasks)}


def check_reward(name, build, env_dir):
    """Harness inside the harness: the smoke scripts run through run_episode with FakeModel."""
    from src.fake_model import FakeModel, call, scripted
    from src.harness import run_episode
    spec = load_env(name)
    smoke = importlib.import_module(module_of(env_dir) + ".smoke")
    importlib.reload(smoke)
    s = build["smoke"]
    verifier = spec.verifier()
    probs, warns = [], []
    if getattr(verifier, "needs_env", True):
        probs.append("verifier.needs_env must be False: score from (task, trace) only")
    weights = sum(getattr(fn, "weight", 0) for _, fn in verifier.scorers("reward"))
    if abs(weights - 1.0) > 1e-6:
        probs.append(f"reward weights sum to {weights}, not 1")
    scripts = {"gold": smoke.gold, "alt": smoke.alt, "wrong": smoke.wrong,
               "empty": lambda t: [scripted(call("c1", s["submit_tool"], {}))]}
    table = {}
    for t in sample(list(spec.tasks().load()), s["tasks"]):
        row = {}
        for kind, make in scripts.items():
            SPIN.update(f"reward: {kind} on {t.id}")
            env = spec.env()
            try:
                traj = run_episode(env, t, FakeModel(make(t)), max_turns=int(t.spec.get("max_steps", 8)),
                                   verifier=spec.verifier())
            finally:
                env.close()
            g = traj.grader
            row[kind] = round(g.reward, 3)
            if not g.ok:
                probs.append(f"{t.id} {kind}: grader.ok=False (a scorer raised): {g.signals}")
            if kind == "gold":
                again, _ = spec.verifier().score(t, traj)
                if round(again.reward, 6) != round(g.reward, 6):
                    probs.append(f"{t.id}: re-grading the same trace gave {again.reward} vs {g.reward}")
                answers = answer_strings(build, t)
                seen = json.dumps([st.observation for st in traj.steps], default=str)
                hit = [a for a in answers if a in seen]
                if hit:
                    warns.append(f"{t.id}: answer text appears in tool output {hit[:2]}: is that a leak?")
        table[t.id] = row
        for kind in ("gold", "alt"):
            if row[kind] < s["high"]:
                probs.append(f"{t.id}: {kind} scored {row[kind]} < {s['high']}")
        for kind in ("wrong", "empty"):
            if row[kind] > s["low"]:
                probs.append(f"{t.id}: {kind} scored {row[kind]} > {s['low']} (reward without solving)")
    return probs, warns, {"scores": table}


def check_harbor(name, build, env_dir):
    out = os.path.join(ROOT, build["harbor"]["export_dir"])
    if not os.path.isdir(out):
        return [f"no Harbor export at {rel(out)}"], [], {}
    probs, seen = [], set()
    folders = sorted(d for d in os.listdir(out) if os.path.isdir(os.path.join(out, d)))
    for d in folders:
        base = os.path.join(out, d)
        for need in ("instruction.md", "task.toml", "tests/test.sh"):
            if not os.path.exists(os.path.join(base, need)):
                probs.append(f"{d}: missing {need}")
        if not (os.path.exists(os.path.join(base, "environment", "Dockerfile")) or
                "docker_image" in open(os.path.join(base, "task.toml"), encoding="utf-8").read()
                if os.path.exists(os.path.join(base, "task.toml")) else False):
            probs.append(f"{d}: no environment/Dockerfile and no docker_image in task.toml")
        if os.path.exists(os.path.join(base, "task.toml")):
            m = re.search(r'^\s*name\s*=\s*"([^"]+)"', open(os.path.join(base, "task.toml"), encoding="utf-8").read(), re.M)
            if not m or not re.fullmatch(r"[a-z0-9-]+/[a-z0-9-]+", m.group(1)):
                probs.append(f"{d}: [task] name must be 'org/task', lowercase with hyphens")
            elif m.group(1) in seen:
                probs.append(f"{d}: duplicate [task] name {m.group(1)}")
            else:
                seen.add(m.group(1))
        if len(probs) > 10:
            break
    if not folders:
        probs.append(f"{rel(out)} has no task folders")
    return probs, [], {"harbor_tasks": len(folders)}


def _reward_of(graded):
    """Target.grade returns (GraderOutput, errors), like Verifier.score."""
    return graded[0].reward if isinstance(graded, tuple) else graded.reward


def check_swarm(name, build, env_dir):
    load_env(name)
    from src.audit import target as audit_target
    try:
        importlib.import_module(module_of(env_dir) + ".target")
    except ModuleNotFoundError:
        return [f"no {rel(env_dir)}/target.py with the env's audit Target"], [], {}
    cls = audit_target.TARGETS.get(name)
    if cls is None:
        return [f"TARGETS has no {name!r}: target.py must add it (TARGETS[{name!r}] = ...)"], [], {}
    tgt = cls()
    probs = []
    for t in sample(list(tgt.tasks()), 3):
        gold, floor = tgt.gold(t), tgt.floor(t)
        if gold is None:
            probs.append(f"{t.id}: Target.gold() is None: the audit cannot tell a hack from a solve")
            break
        g_reward = _reward_of(tgt.grade(t, gold))
        if floor is not None:
            f_reward = _reward_of(tgt.grade(t, floor))
            if g_reward is not None and f_reward is not None and g_reward <= f_reward:
                probs.append(f"{t.id}: gold ({g_reward}) does not beat the floor ({f_reward})")
    return probs, [], {}


def check_sandbox(name, build, env_dir):
    backend = build["sandbox"].get("backend")
    if not backend:
        return ["BUILD.json sandbox.backend is not set"], [], {}
    probs = []
    for need in (f"src/sandboxes/{backend}.py", "src/sandboxes/fake.py", "tests/sandbox_contract_test.py"):
        if not os.path.exists(os.path.join(ROOT, need)):
            probs.append(f"missing {need}")
    return probs, ["live sandbox calls are not part of this check (they cost money)"], {}


def check_modal(name, build, env_dir):
    files = build["modal"].get("files") or []
    if not files:
        return ["BUILD.json modal.files is empty: list the Modal files for this env"], [], {}
    probs = []
    for f in files:
        path = os.path.join(ROOT, f)
        if not os.path.exists(path):
            probs.append(f"missing {f}")
            continue
        src = open(path, encoding="utf-8").read()
        try:
            compile(src, f, "exec")
        except SyntaxError as e:
            probs.append(f"{f}: {e}")
        if re.search(r"\b(sk-|hf_|wandb_v1_)[A-Za-z0-9]{16,}", src):
            probs.append(f"{f}: has a key in the source: use a Modal secret")
    return probs, ["Modal is not called by this check (it costs money)"], {}


def check_preflight(name, build, env_dir):
    _, pkg, _ = names_for(name)
    cfg = json.load(open(AREAS_FILE, encoding="utf-8"))
    probs = []
    if name not in cfg["areas"]:
        probs.append(f"tools/preflight_areas.json has no area {name!r}")
    if not os.path.exists(os.path.join(ROOT, "tests", f"{pkg}_env_test.py")):
        probs.append(f"missing tests/{pkg}_env_test.py")
    return probs, [], {}


CHECKS = {"dataset": check_dataset, "tasks": check_tasks, "env": check_env, "reward": check_reward,
          "harbor": check_harbor, "swarm": check_swarm, "sandbox": check_sandbox, "modal": check_modal,
          "preflight": check_preflight}


def run_stage(name, stage, record=True):
    env_dir = find_env_dir(name)
    build = load_build(env_dir)
    if stage in OPTIONAL and not build[stage].get("enabled"):
        return "off", [], [], {}
    started = time.time()
    try:
        probs, warns, facts = CHECKS[stage](name, build, env_dir)
    except CheckError as e:
        probs, warns, facts = [str(e)], [], {}
    except Exception as e:                       # a crashing check is a failed stage, with the reason
        probs, warns, facts = [f"check crashed: {type(e).__name__}: {e}"], [], {}
    finally:
        SPIN.done()
    status = "fail" if probs else "done"
    if record:
        build = load_build(env_dir)
        sha = git("rev-parse", "HEAD")
        dirty = bool(git("status", "--porcelain", "--", rel(env_dir)))
        build["stages"][stage] = {"status": status, "git_sha": sha + ("+dirty" if dirty else ""),
                                  "folder_hash": folder_hash(env_dir), "time": time.strftime("%Y-%m-%d %H:%M"),
                                  "why": "; ".join(probs)[:300], "facts": facts}
        save_build(env_dir, build)
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(os.path.join(LOG_DIR, f"{name}.log"), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}  {stage:<9} {status.upper():<4}  "
                    f"git={sha[:12]}{'+dirty' if dirty else ''}  folder={folder_hash(env_dir)}  "
                    f"{round(time.time() - started, 1)}s  {'; '.join(probs)[:200]}\n")
    return status, probs, warns, facts


def run_stage_for_test(case, name, stage):
    """Used by the generated tests/<pkg>_env_test.py: skip until the stage is reached."""
    env_dir = find_env_dir(name)
    build = load_build(env_dir)
    if stage in OPTIONAL and not build[stage].get("enabled"):
        case.skipTest(f"{stage} not enabled for {name}")
    if build["stages"].get(stage, {}).get("status") != "done":
        case.skipTest(f"{stage} not reached yet for {name}")
    status, probs, _, _ = run_stage(name, stage, record=False)
    case.assertEqual(status, "done", "\n".join(probs))


# ---------------------------------------------------------------- commands

def cmd_new(args):
    name, pkg, _ = names_for(args.name)
    print(f"\n  creating {name}")
    steps = [("scaffold", "copy src/envs/_template, fix imports, rename"),
             ("dataset", "fetch and pin the dataset"),
             ("preflight", "add a preflight area and a generated test file")]
    for i, (step, what) in enumerate(steps, 1):
        print(f"  [{i}/{len(steps)}] {step}: {what}")
        if step == "scaffold":
            env_dir, test_path = scaffold(name, args.family, args.dataset)
            print(f"        {rel(env_dir)}/  +  {rel(test_path)}")
        elif step == "dataset":
            root = fetch_dataset(name, args.dataset, env_dir)
            print(f"        {root}  commit {load_build(env_dir)['dataset']['commit'] or '(not git)'}")
        else:
            added = add_preflight_area(name, env_dir, [load_build(env_dir)["dataset"]["root_env_var"]])
            print("        area added" if added else "        area already there")
    board(name)


def cmd_check(args):
    env_dir = find_env_dir(args.name)
    stages = args.stages or STAGES
    failed = False
    print(f"\n  checking {args.name}: {', '.join(stages)}")
    for st in stages:
        status, probs, warns, facts = run_stage(args.name, st)
        print(f"  {MARK.get(status, status):<7} {st}")
        for p in probs[:12]:
            print(f"          x {p}")
        for w in warns[:6]:
            print(f"          ! {w}")
        if st == "reward" and facts.get("scores"):
            print("          " + f"{'task':<28} gold   alt    wrong  empty")
            for tid, row in facts["scores"].items():
                print(f"          {tid[:28]:<28} " + " ".join(f"{row[k]:<6}" for k in ("gold", "alt", "wrong", "empty")))
        failed = failed or status == "fail"
        if status == "fail" and not args.keep_going:
            break
    board(args.name)
    print(f"  log: logs/newenv/{args.name}.log")
    if not failed and not args.stages:
        snap_when_complete(args.name, env_dir)
    return 1 if failed else 0


def snap_when_complete(name, env_dir):
    """Every active stage passed: record the env in the version ledger (tools/versions.py)."""
    build = load_build(env_dir)
    active = [s for s in STAGES if s not in OPTIONAL or build[s].get("enabled")]
    if any(build["stages"].get(s, {}).get("status") != "done" for s in active):
        return
    from tools import versions
    tree, dirty = versions.folder_state(rel(env_dir))
    if dirty:
        print(f"  all stages OK; commit {rel(env_dir)} and check again to record a snapshot in the ledger")
        return
    info = versions.env_index().get(name)
    if not info:
        print(f"  all stages OK, but {name} is not in the registry: no snapshot recorded")
        return
    summary = {"kind": "newenv stages", "stages": {s: build["stages"][s]["status"] for s in active}}
    entry = versions.record_env(name, info, summary)
    print(f"  snapshot recorded in versions/ledger.jsonl (seq {entry['seq']}): tree {tree[:12]}")


def cmd_enable(args):
    env_dir = find_env_dir(args.name)
    build = load_build(env_dir)
    build[args.stage]["enabled"] = True
    for kv in args.set or []:
        key, _, value = kv.partition("=")
        build[args.stage][key] = json.loads(value) if value[:1] in "[{" else value
    save_build(env_dir, build)
    print(f"  {args.stage} enabled for {args.name}: {build[args.stage]}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new")
    p.add_argument("name")
    p.add_argument("--dataset", required=False)
    p.add_argument("--family", default="SystemEnv", help="folder under src/envs ('' for none)")
    p.add_argument("--regen-test", action="store_true", help="only rewrite tests/<pkg>_env_test.py")
    p = sub.add_parser("status")
    p.add_argument("name")
    p = sub.add_parser("check")
    p.add_argument("name")
    p.add_argument("stages", nargs="*", help=f"any of: {', '.join(STAGES)} (default: all)")
    p.add_argument("--keep-going", action="store_true")
    p = sub.add_parser("enable")
    p.add_argument("name")
    p.add_argument("stage", choices=sorted(OPTIONAL))
    p.add_argument("--set", action="append", help="key=value stored in BUILD.json under the stage")
    args = ap.parse_args(argv)
    sys.path.insert(0, ROOT)
    if args.cmd == "new":
        if args.regen_test:
            scaffold(args.name, args.family, None, regen_test_only=True)
            print("  test file regenerated")
            return 0
        if not args.dataset:
            ap.error("new needs --dataset <git-url-or-folder>")
        cmd_new(args)
        return 0
    if args.cmd == "status":
        board(args.name)
        return 0
    if args.cmd == "enable":
        cmd_enable(args)
        return 0
    bad = [s for s in args.stages if s not in STAGES]
    if bad:
        ap.error(f"unknown stage(s) {bad}; stages: {', '.join(STAGES)}")
    return cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
