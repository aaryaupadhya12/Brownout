"""Brownout in the terminal: a small shell with slash commands, like Claude Code's.

    brownout                                   # interactive: type /help
    brownout create-environment <name> <dataset> [--family SystemEnv]
    brownout status <name>                     # any slash command works as arguments too
    brownout track                             # public releases vs research, by SHA
    brownout board                             # the same, drag and drop, in the browser

It wraps tools/newenv.py and tools/preflight.py. The parts that need code written (tasks, env,
reward, integrations) go to Claude Code (`claude`) if it is installed, or to you. Standard library only;
offline unless you start Claude Code, which asks before anything that costs money.
"""

import glob
import os
import shlex
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
TTY = sys.stdout.isatty()
BOLD, DIM, GREEN, RED, CYAN, RESET = (("\033[1m", "\033[2m", "\033[32m", "\033[31m", "\033[36m", "\033[0m")
                                      if TTY else ("",) * 6)
INTEGRATIONS = ["harbor", "swarm", "sandbox", "modal"]
SANDBOXES = ["daytona", "docker", "modal", "other"]


def run(*args, check=False):
    """Run a command from the repo root, streaming its output; return the exit code."""
    code = subprocess.call(list(args), cwd=ROOT)
    if check and code:
        print(f"{RED}  exit {code}{RESET}")
    return code


def newenv(*args):
    return run(PY, "-m", "tools.newenv", *args)


def ask(question, default=""):
    try:
        answer = input(f"{CYAN}  ? {question}{RESET} " + (f"{DIM}[{default}]{RESET} " if default else ""))
    except EOFError:
        answer = ""
    return answer.strip() or default


def yes(question, default=False):
    return ask(question + " (y/n)", "y" if default else "n").lower().startswith("y")


def step(n, total, text):
    print(f"\n{BOLD}  [{n}/{total}] {text}{RESET}")


def claude_path():
    return shutil.which("claude") or next(iter(glob.glob(os.path.expanduser("~/.local/bin/claude*"))), None)


def env_exists(name):
    pkg = name.replace("-", "_")
    return any(os.path.basename(os.path.dirname(p)) == pkg
               for p in glob.glob(os.path.join(ROOT, "src", "envs", "**", "BUILD.json"), recursive=True))


# ---------------------------------------------------------------- commands

def cmd_create_environment(args):
    """<name> <dataset-git-url-or-folder> [--family F] | build a new env, stage by stage"""
    family = "SystemEnv"
    if "--family" in args:
        i = args.index("--family")
        family = args[i + 1] if i + 1 < len(args) else family
        args = args[:i] + args[i + 2:]
    name = args[0] if args else ask("env name (lowercase, hyphens):")
    dataset = args[1] if len(args) > 1 else None
    total = 5

    step(1, total, "preflight: is the repo clean against origin?")
    if run(PY, "tools/preflight.py") and not yes("preflight did not pass. Continue anyway?"):
        return 1

    step(2, total, f"scaffold {name}")
    if env_exists(name):
        print(f"  {name} exists: resuming from its board")
        newenv("status", name)
    else:
        dataset = dataset or ask("dataset (git URL or folder):")
        if not dataset or newenv("new", name, "--dataset", dataset, "--family", family):
            return 1

    step(3, total, "integrations")
    chosen = [i for i in INTEGRATIONS if yes(f"add {i}?")]
    for item in chosen:
        extra = []
        if item == "sandbox":
            backend = ask(f"which sandbox ({'/'.join(SANDBOXES)}):", "daytona")
            extra = ["--set", f"backend={backend}"]
        newenv("enable", name, item, *extra)

    step(4, total, "write tasks, env, reward" + (" and " + ", ".join(chosen) if chosen else ""))
    claude = claude_path()
    who = ask("who writes the code: [c]laude code, [m]e, [s]kip", "c" if claude else "m").lower()[:1]
    if who == "c" and claude:
        prompt = (f"/create-environment {name} {dataset or ''} --family {family}\n"
                  f"The brownout CLI already ran preflight and the scaffold; resume from "
                  f"`python -m tools.newenv status {name}`. The user chose these integrations: "
                  f"{', '.join(chosen) or 'none'} (already enabled: do not ask again). Do steps 1 to 5, "
                  f"asking before the reward as the skill says. Stop before step 6: the CLI runs the final check.")
        print(f"{DIM}  starting Claude Code; exit it (/exit) to come back here{RESET}")
        subprocess.call([claude, prompt], cwd=ROOT)
    elif who == "c":
        print("  Claude Code (`claude`) is not on PATH; write the files yourself.")
        who = "m"
    if who == "m":
        print("  edit DATASET.md, tasks.py, env.py, verifier.py, smoke.py in the env folder")
        print(f"  steps: .claude/skills/create-environment/SKILL.md   check one stage: /check {name} <stage>")
        ask("press Enter when done")

    step(5, total, "check every stage through the harness")
    return newenv("check", name, "--keep-going")


def cmd_status(args):
    """<name> | the build board"""
    return newenv("status", *args)


def cmd_check(args):
    """<name> [stage ...] [--keep-going] | run checks"""
    return newenv("check", *args)


def cmd_enable(args):
    """<name> harbor|swarm|sandbox|modal [--set k=v] | turn on an integration"""
    return newenv("enable", *args)


def cmd_envs(args):
    """ | list registered envs; * marks ones built with /create-environment"""
    built = {os.path.basename(os.path.dirname(p)) for p in
             glob.glob(os.path.join(ROOT, "src", "envs", "**", "BUILD.json"), recursive=True)}
    out = subprocess.run([PY, "-c", "from src.registry import names; print('\\n'.join(names()))"],
                         cwd=ROOT, capture_output=True, text=True)
    if out.returncode:
        print(out.stderr.strip().splitlines()[-1] if out.stderr.strip() else "  registry failed")
        return 1
    for name in out.stdout.split():
        print(f"  {'*' if name.replace('-', '_') in built else ' '} {name}")
    return 0


def cmd_preflight(args):
    """[--base REF] [--install] | the pre-push checks, by hand"""
    return run(PY, "tools/preflight.py", *args)


def cmd_precheck_model(args):
    """<model dir> [--reference DIR] [--hashes] [--strict] | read a model folder's files before anything loads them"""
    return run(PY, "-m", "tools.model_precheck", *args)


def cmd_support_check(args):
    """[--strict] | compare this machine with Docs/SUPPORTED_VERSIONS.html (Claude Code, Daytona, packages, pins)"""
    return run(PY, "-m", "tools.support_check", *args)


def cmd_gpu(args):
    """doctor|ssh-config|use|colab|check|push|setup|run|jobs|logs|kill|pull|top|stats|shell | Brownout on a rented Colab GPU over ssh (Docs/COLAB_GPU.md)"""
    return run(PY, "-m", "tools.gpu", *args)


def cmd_bible(args):
    """[check|status|dashboard --open] | production cases: are they all still there? (PROD_BIBLE.md)"""
    return run(PY, "tools/prod_bible.py", *(args or ["status"]))


def cmd_freeze(args):
    """ | freeze every passing test: from now on it must keep passing, unchanged, or pushes are blocked"""
    return run(PY, "tools/preflight.py", "--freeze")


def cmd_test(args):
    """[module] | offline tests (all, or e.g. tests.newenv_test)"""
    if args:
        return run(PY, "-m", "unittest", *args)
    return run(PY, "-m", "unittest", "discover", "-s", "tests", "-p", "*_test*.py")


def cmd_log(args):
    """[n] | last preflight runs"""
    path = os.path.join(ROOT, "logs", "preflight", "history.log")
    if not os.path.exists(path):
        print("  no preflight runs yet")
        return 0
    with open(path, encoding="utf-8") as f:
        for line in f.readlines()[-int(args[0] if args else 10):]:
            print("  " + line.rstrip())
    return 0


def versions(*args):
    return run(PY, "-m", "tools.versions", *args)


def cmd_track(args):
    """ | public releases and research side by side, pinned by SHA, plus what drifted"""
    return versions("track")


def cmd_release(args):
    """<x.y.z> -m "notes" [--attach FILE ...] | record a public release and tag it v<x.y.z>"""
    return versions("release", *args)


def cmd_research(args):
    """<slug> -m "notes" [--status open|done|dropped|promoted] [--into x.y.z] [--attach FILE ...] | record research"""
    return versions("research", *args)


def cmd_dashboard(args):
    """ | write and open the versions dashboard (logs/dashboard.html)"""
    return versions("dashboard", "--open")


def cmd_board(args):
    """[--port N] | drag-and-drop board in the browser: releases, research, envs and runs (Ctrl+C stops it)"""
    return run(PY, "-m", "tools.board", *args)


def cmd_snap(args):
    """<env> | run an env's checks; record a snapshot with its SHA only if they pass"""
    return versions("snap", *args)


def cmd_scan(args):
    """[folder] | log saved trajectories (default runs/) not logged yet; never edits them"""
    return versions("scan", *args)


def cmd_run(args):
    """<env> --provider P --model M [src.run options] | run episodes, then log the run with its SHA"""
    if not yes("this calls a model API and costs money. Run it?"):
        return 1
    return versions("run", *args)


def cmd_claude(args):
    """[prompt] | open Claude Code in this repo"""
    claude = claude_path()
    if not claude:
        print("  Claude Code (`claude`) is not on PATH")
        return 1
    return subprocess.call([claude] + ([" ".join(args)] if args else []), cwd=ROOT)


def cmd_help(args):
    """ | this list"""
    for name, fn in COMMANDS.items():
        usage, _, what = (fn.__doc__ or "").rpartition("| ")
        print(f"  {BOLD}/{name}{RESET} {usage.strip()}\n      {DIM}{what.strip()}{RESET}")
    print(f"  {BOLD}/exit{RESET}")
    return 0


COMMANDS = {"create-environment": cmd_create_environment, "status": cmd_status, "check": cmd_check,
            "enable": cmd_enable, "envs": cmd_envs, "preflight": cmd_preflight, "precheck-model": cmd_precheck_model,
            "support-check": cmd_support_check, "gpu": cmd_gpu, "bible": cmd_bible, "freeze": cmd_freeze, "test": cmd_test,
            "log": cmd_log, "track": cmd_track, "release": cmd_release,
            "research": cmd_research, "dashboard": cmd_dashboard, "board": cmd_board,
            "snap": cmd_snap, "scan": cmd_scan, "run": cmd_run, "claude": cmd_claude, "help": cmd_help}


def dispatch(words):
    name = words[0].lstrip("/")
    matches = [c for c in COMMANDS if c == name] or [c for c in COMMANDS if c.startswith(name)]
    if len(matches) != 1:
        print(f"  unknown command /{name}" + (f" (did you mean: {', '.join('/' + m for m in matches)})"
                                               if matches else "; type /help"))
        return 2
    try:
        return COMMANDS[matches[0]](words[1:])
    except KeyboardInterrupt:
        print("\n  stopped")
        return 130


def repl():
    branch = subprocess.run(["git", "branch", "--show-current"], cwd=ROOT, capture_output=True,
                            text=True).stdout.strip()
    print(f"{BOLD}  Brownout{RESET} {DIM}{ROOT}  ({branch or 'no branch'}){RESET}")
    print(f"{DIM}  /help for commands, /exit to leave{RESET}")
    while True:
        try:
            line = input(f"\n{BOLD}> {RESET}").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line in ("/exit", "/quit", "exit", "quit"):
            return 0
        if not line.startswith("/"):
            print("  commands start with /  (type /help). To ask Claude: /claude <your request>")
            continue
        try:
            words = ([w.strip("\"'") for w in shlex.split(line, posix=False)] if os.name == "nt"
                     else shlex.split(line))      # posix=False keeps Windows backslashes
        except ValueError as e:
            print(f"  {e}")
            continue
        dispatch(words)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    sys.stdout.reconfigure(line_buffering=True)  # keep our lines in order with the commands' output
    if os.name == "nt":
        os.system("")                    # turn on ANSI colours in the Windows console
    if not argv:
        return repl()
    if argv[0] in ("-h", "--help"):
        print(__doc__)
        return cmd_help([])
    return dispatch(argv)


if __name__ == "__main__":
    sys.exit(main())
