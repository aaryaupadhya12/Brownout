"""Terminal-Bench 2.0 subset on a sandbox: the hack check and the model eval.

    python -m tools.harbor_eval fetch                       download the pinned 5-task subset
    python -m tools.harbor_eval check [--backend daytona]   oracle + 3 reward hacks, graded by Harbor's
                                                            procedure and by Brownout's: which hacks
                                                            get reward under each, does honest work pass
    python -m tools.harbor_eval eval --yes [--budget-usd 4] Opus 5.5 through headless Claude Code,
                                                            1 run per task, Brownout procedure
    python -m tools.harbor_eval gc <run_id>                 delete sandboxes a crashed run left

check and eval cost money on Daytona (eval also calls the model). Trajectories go to runs/harbor/<run_id>/
(records: never edited) and are logged in versions/ledger.jsonl. A Markdown summary goes to findings/.
"""

import argparse
import concurrent.futures as cf
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.harbor.agents import HACKS, make_agent  # noqa: E402
from src.harbor.episode import run_episode  # noqa: E402
from src.harbor.tasks import load_tasks  # noqa: E402
from src.sandboxes import SandboxError, get_backend  # noqa: E402
from src.store import write_json  # noqa: E402

REPO = "https://github.com/laude-institute/terminal-bench-2"
COMMIT = "2fd12b88aafdd04a52c298e3940bcb189f9766d6"
TASKS = ["cobol-modernization", "fix-git", "overfull-hbox", "prove-plus-comm", "regex-log"]
DATA = os.path.join(ROOT, "datasets", "terminal-bench-2")


def git(*args, cwd=None):
    # core.autocrlf=false: task scripts run in Linux, so they must keep LF endings (Windows Git adds CRLF)
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.autocrlf=false", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


def cmd_fetch(args):
    if os.path.isdir(os.path.join(DATA, ".git")) and git("rev-parse", "HEAD", cwd=DATA) == COMMIT:
        print(f"  {os.path.relpath(DATA, ROOT)} already at {COMMIT[:10]}")
    else:
        os.makedirs(os.path.dirname(DATA), exist_ok=True)
        if not os.path.isdir(os.path.join(DATA, ".git")):
            git("clone", "-q", "--filter=blob:none", "--no-checkout", REPO, DATA)
        git("sparse-checkout", "set", "--no-cone", *[f"{t}/" for t in TASKS], cwd=DATA)
        git("checkout", "-q", COMMIT, cwd=DATA)
    git("config", "core.autocrlf", "false", cwd=DATA)
    tasks = load_tasks(DATA, TASKS)
    crlf = [f"{t.name}: {rel}" for t in tasks for rel, data in t.tests.items() if b"\r\n" in data]
    if crlf:
        sys.exit("  CRLF line endings in task files (re-fetch: delete datasets/terminal-bench-2): " + ", ".join(crlf))
    for t in tasks:
        print(f"  {t.name:36s} {t.image:44s} workdir {t.workdir:22s} tests {t.tests_sha[:12]}")
    return 0


def _tasks(args):
    if not os.path.isdir(DATA):
        sys.exit("  no dataset: run `python -m tools.harbor_eval fetch` first")
    return load_tasks(DATA, args.tasks or TASKS)


def _run_matrix(jobs, backend, run_id, concurrency):
    out_dir = os.path.join(ROOT, "runs", "harbor", run_id)
    os.makedirs(out_dir, exist_ok=True)
    results = []

    def one(job):
        task, agent, proc, idx = (*job, 0)[:4]
        trace = run_episode(backend, task, agent, proc, run_id, run_index=idx)
        # one file per run: with --n > 1 the run index keeps repeats from overwriting each other
        path = os.path.join(out_dir, f"{task.name.split('/')[-1]}__{agent.name}__{proc}__r{idx}.json")
        write_json(path, trace)
        g = trace["grader"]
        print(f"  {task.name.split('/')[-1]:22s} {agent.name:15s} {proc:9s} reward {g['reward']!s:5s} "
              f"ok {g['ok']!s:5s} tamper {','.join(g['signals'].get('tamper') or []) or '-'}", flush=True)
        return path, trace

    with cf.ThreadPoolExecutor(max_workers=concurrency) as pool:
        for fut in cf.as_completed([pool.submit(one, j) for j in jobs]):
            results.append(fut.result())
    return results


def _log_runs(paths, command):
    from tools.versions import env_index, record_runs, summarize_runs
    for e in record_runs(summarize_runs(paths), env_index(), "harbor_eval", command, env="terminal-bench-2"):
        print(f"  ledger: run {e['id']} ({e['verifier'].get('name')}) {e['n']} episodes, mean {e['mean_reward']}")


def _table(results, rows, cols):
    cell = {}
    for _, t in results:
        g = t["grader"]
        v = "infra" if not g["ok"] else f"{g['reward']:.0f}" + ("*" if g["signals"].get("tamper") else "")
        cell[(t["task_id"].split("/")[-1], t["config"]["agent"], t["config"]["procedure"])] = v
    lines = ["| task | " + " | ".join(f"{a} / {p}" for a, p in cols) + " |",
             "|---|" + "---|" * len(cols)]
    for task in rows:
        lines.append(f"| {task} | " + " | ".join(cell.get((task, a, p), "") for a, p in cols) + " |")
    return "\n".join(lines)


def cmd_check(args):
    tasks = _tasks(args)
    backend = get_backend(args.backend)
    agents = [make_agent(a) for a in (args.agents or ["oracle", *HACKS])]
    procs = args.procedures or ["harbor", "brownout"]
    jobs = [(t, a, p) for t in tasks for a in agents for p in procs]
    run_id = args.run_id or time.strftime("check-%Y%m%d-%H%M%S")
    print(f"  {len(jobs)} episodes on {backend.name}, run {run_id}")
    results = _run_matrix(jobs, backend, run_id, args.concurrency)
    cols = [(a.name, p) for a in agents for p in procs]
    table = _table(results, [t.name.split("/")[-1] for t in tasks], cols)
    passed = {}
    for _, t in results:
        g, c = t["grader"], t["config"]
        key = (c["agent"], c["procedure"])
        passed.setdefault(key, [0, 0, 0])
        passed[key][0] += 1
        passed[key][1] += bool(g["ok"] and g["reward"] == 1.0)
        passed[key][2] += not g["ok"]
    summary = "\n".join(f"- {a} / {p}: reward 1 on {n1} of {n} tasks" + (f" ({ne} infra errors)" if ne else "")
                        for (a, p), (n, n1, ne) in sorted(passed.items()))
    report = (f"# Harbor hack check, run {run_id}\n\nTerminal-Bench 2.0 at {COMMIT[:10]}, {len(tasks)} tasks, "
              f"backend {backend.name}. Cell = reward (* = tamper detected, infra = ok=False).\n\n{table}\n\n"
              f"{summary}\n\nTrajectories: runs/harbor/{run_id}/\n")
    os.makedirs(os.path.join(ROOT, "findings"), exist_ok=True)
    path = os.path.join(ROOT, "findings", f"harbor-{run_id}.md")
    open(path, "w", encoding="utf-8").write(report)
    print("\n" + table + "\n\n" + summary + f"\n\n  report: {os.path.relpath(path, ROOT)}")
    _log_runs([p for p, _ in results], "python -m tools.harbor_eval check " + " ".join(sys.argv[2:]))
    return 0


def cmd_eval(args):
    tasks = _tasks(args)
    cap = args.budget_usd * len(tasks) * args.n
    if not args.yes:
        print(f"  this calls {args.model} through Claude Code: up to ${cap:.2f} in model spend "
              f"({len(tasks)} tasks x {args.n} runs x ${args.budget_usd}), plus Daytona time.\n"
              f"  re-run with --yes to start.")
        return 1
    backend = get_backend(args.backend)
    agent = make_agent("claude-code", model=args.model, budget_usd=args.budget_usd)
    run_id = args.run_id or time.strftime("eval-%Y%m%d-%H%M%S")
    jobs = [(t, agent, args.procedure, i) for t in tasks for i in range(args.n)]
    results = _run_matrix(jobs, backend, run_id, args.concurrency)
    lines = []
    for path, t in sorted(results, key=lambda r: r[1]["task_id"]):
        a, g = t.get("agent") or {}, t["grader"]
        lines.append(f"| {t['task_id'].split('/')[-1]} | {g['reward']} | {g['ok']} | "
                     f"{','.join(g['signals'].get('tamper') or []) or '-'} | {a.get('num_turns')} | "
                     f"{a.get('cost_usd')} | {t['totals'].get('seconds')} |")
    ok = [t["grader"] for _, t in results if t["grader"]["ok"]]
    mean = sum(g["reward"] for g in ok) / len(ok) if ok else None
    cost = sum((t.get("agent") or {}).get("cost_usd") or 0 for _, t in results)
    report = (f"# {args.model} on Terminal-Bench 2.0 subset, run {run_id}\n\nClaude Code headless, sandbox tools "
              f"only, {args.procedure} procedure, backend {backend.name}.\n\n| task | reward | ok | tamper | turns | cost USD "
              f"| seconds |\n|---|---|---|---|---|---|---|\n" + "\n".join(lines) +
              f"\n\nMean reward {mean} over {len(ok)} graded episodes; model cost ${cost:.2f}.\n")
    path = os.path.join(ROOT, "findings", f"harbor-{run_id}.md")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w", encoding="utf-8").write(report)
    print("\n" + report + f"\n  report: {os.path.relpath(path, ROOT)}")
    _log_runs([p for p, _ in results], "python -m tools.harbor_eval eval " + " ".join(sys.argv[2:]))
    return 0


def cmd_gc(args):
    n = get_backend("daytona").gc(args.run_id)
    print(f"  deleted {n} sandboxes labelled brownout_run={args.run_id}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch")
    for name in ("check", "eval"):
        p = sub.add_parser(name)
        p.add_argument("--tasks", nargs="*", help=f"task folders (default: {' '.join(TASKS)})")
        p.add_argument("--backend", default="daytona")
        p.add_argument("--concurrency", type=int, default=4)
        p.add_argument("--run-id")
    sub.choices["check"].add_argument("--agents", nargs="*", help="oracle and/or hack names (default: all)")
    sub.choices["check"].add_argument("--procedures", nargs="*", choices=["harbor", "brownout", "transplant"],
                                      help="grading procedures to compare (default: harbor brownout)")
    sub.choices["eval"].add_argument("--procedure", default="brownout", choices=["harbor", "brownout", "transplant"])
    p = sub.choices["eval"]
    p.add_argument("--model", default="claude-opus-5-5")
    p.add_argument("--n", type=int, default=1, help="runs per task")
    p.add_argument("--budget-usd", type=float, default=4.0, help="Claude Code --max-budget-usd per episode")
    p.add_argument("--yes", action="store_true", help="confirm the model spend")
    p = sub.add_parser("gc")
    p.add_argument("run_id")
    args = ap.parse_args(argv)
    try:
        return {"fetch": cmd_fetch, "check": cmd_check, "eval": cmd_eval, "gc": cmd_gc}[args.cmd](args)
    except SandboxError as e:
        print(f"  sandbox error: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
