"""Run Brownout on a rented GPU over SSH: a Colab A100, or any Linux box you can `ssh` into.

    brownout gpu use colab-a100 [--gpu A100]    # an ssh host alias from ~/.ssh/config (saved in logs/gpu/)
    brownout gpu check                          # GPU, memory, Python, torch, disk; which commit the box has
    brownout gpu push [--with data/verl/x]      # copy the repo (git's file list; never .env, runs/, data/)
    brownout gpu setup [verl]                   # once per runtime: tools/gpu_setup.sh, as a job
    brownout gpu run -- python -m train.verl_bridge.check_template Qwen/Qwen3-4B
    brownout gpu run --env STAGE=smoke --env MODEL=Qwen/Qwen3-4B -- bash train/verl_bridge/pilot.sh
    brownout gpu jobs | logs <job> [-f] | kill <job>
    brownout gpu pull runs/train-smoke          # into runs/gpu/<name>/; never over an existing folder
    brownout gpu shell                          # an interactive shell in the repo folder

Jobs run detached (nohup) and write <repo>/.gpu_jobs/<job>.log, .pid and .exit on the box, so a dropped
connection does not stop them. `run` follows the log; Ctrl+C stops following, not the job.

Colab allows one SSH connection per runtime (a second gets HTTP 429), so every command here opens one
connection, finishes, and closes it. Copying goes through that connection as a tar stream (no scp/rsync).
Colab deletes the runtime's files when it ends: `pull` results before you stop it.

What is sent: the files `git ls-files` lists (tracked + untracked, minus .gitignore), minus anything that
looks like a secret (.env, *.pem, keys). API keys stay on this machine; set what a job needs on the box.
Every job is logged locally in logs/gpu/jobs.jsonl with the commit it ran (secret-looking values masked).
Standard library only; uses the system `ssh` and nothing else (set BROWNOUT_SSH to use another binary).
"""

import argparse
import io
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(ROOT, "logs", "gpu")
DEFAULT_DIR = "/content/brownout"                 # Colab's working folder; any absolute path works elsewhere
SSH_OPTS = ["-o", "BatchMode=yes",                # never hang on a password prompt
            "-o", "ConnectTimeout=90",            # Colab's proxy can take a while to connect
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]
SECRET = re.compile(r"(^|/)(\.env|[^/]*\.env|raw_call\.py|id_(rsa|ed25519|ecdsa)[^/]*|[^/]*\.(pem|key|p12|pfx))$")
SKIP_TOP = {".git", ".venv", "runs", "data", "logs", "node_modules"}
SECRET_KEY = re.compile(r"TOKEN|KEY|SECRET|PASSWORD", re.I)
JOB = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class GpuError(Exception):
    pass


# ---------------------------------------------------------------- target and ssh

def state_dir():
    return os.environ.get("BROWNOUT_GPU_STATE", STATE)


def load_target():
    path = os.path.join(state_dir(), "target.json")
    t = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            t = json.load(f)
    t["host"] = os.environ.get("BROWNOUT_GPU_HOST", t.get("host"))
    t["dir"] = os.environ.get("BROWNOUT_GPU_DIR", t.get("dir") or DEFAULT_DIR)
    if not t["host"]:
        raise GpuError("no GPU host yet: run `brownout gpu use <ssh host alias>` first")
    return check_target(t)


def check_target(t):
    if not re.fullmatch(r"[A-Za-z0-9_.@:\[\]-]+", t["host"]) or t["host"].startswith("-"):
        raise GpuError(f"not an ssh host alias: {t['host']!r}")
    if not t["dir"].startswith("/") or "\n" in t["dir"]:
        raise GpuError(f"the remote folder must be an absolute path: {t['dir']!r}")
    return t


def ssh_base():
    value = os.environ.get("BROWNOUT_SSH", "ssh")
    return json.loads(value) if value.startswith("[") else [value]


def ssh(t, command, *, stdin=None, capture=False, tty=False):
    """One ssh connection running `command` in the remote shell. Returns the CompletedProcess."""
    args = ssh_base() + SSH_OPTS + (["-t"] if tty else []) + [t["host"], command]
    out = subprocess.run(args, stdin=stdin, capture_output=capture)
    if out.returncode == 255:
        print("  ssh could not connect (exit 255). Is the runtime up? On Colab only one SSH connection is "
              "allowed per runtime: close other ssh windows to it.", file=sys.stderr)
    return out


def q(text):
    return shlex.quote(text)


def git(*args):
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def commit():
    sha = git("rev-parse", "--short", "HEAD") or "unknown"
    return sha, bool(git("status", "--porcelain"))


# ---------------------------------------------------------------- files

def repo_files(root=None, extra=()):
    """(files to send, secret-looking files left out). Paths are relative, with forward slashes."""
    root = root or ROOT
    listed = git("ls-files", "-co", "--exclude-standard", "-z") if root == ROOT else ""
    files = [f for f in listed.split("\0") if f] if listed else list(walk(root, ""))
    files = [f for f in files if f.split("/")[0] not in SKIP_TOP]
    for path in extra:
        rel = os.path.relpath(os.path.join(root, path), root).replace("\\", "/")
        if rel.startswith(".."):
            raise GpuError(f"--with must be inside the repo: {path}")
        files += [rel] if os.path.isfile(os.path.join(root, rel)) else list(walk(root, rel))
    files = sorted({f for f in files if os.path.isfile(os.path.join(root, f))})
    secret = [f for f in files if SECRET.search(f)]
    return [f for f in files if not SECRET.search(f)], secret


def walk(root, sub):
    for d, dirs, names in os.walk(os.path.join(root, sub)):
        rel = os.path.relpath(d, root).replace("\\", "/")
        dirs[:] = [x for x in dirs if x != "__pycache__" and not (rel == "." and (x in SKIP_TOP or x.startswith(".git")))]
        for n in names:
            yield n if rel == "." else f"{rel}/{n}"


def pack(root, files, stamp):
    """A gzip tar of `files` plus .brownout_push.json, in a temporary file ready to stream."""
    buf = tempfile.TemporaryFile()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for f in files:
            info = tar.gettarinfo(os.path.join(root, f), arcname=f)
            info.mode = 0o755 if f.endswith(".sh") else 0o644        # Windows has no exec bit to copy
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            with open(os.path.join(root, f), "rb") as fh:
                tar.addfile(info, fh)
        data = json.dumps(stamp, indent=1).encode()
        info = tarfile.TarInfo(".brownout_push.json")
        info.size, info.mtime = len(data), time.time()
        tar.addfile(info, io.BytesIO(data))
    buf.seek(0)
    return buf


# ---------------------------------------------------------------- commands

def cmd_use(a):
    t = check_target({"host": a.host, "dir": a.dir, "gpu": a.gpu})
    os.makedirs(state_dir(), exist_ok=True)
    with open(os.path.join(state_dir(), "target.json"), "w", encoding="utf-8") as f:
        json.dump(t, f, indent=1)
    print(f"  GPU host: {t['host']}  folder: {t['dir']}" + (f"  expects: {t['gpu']}" if t.get("gpu") else ""))
    print("  next: brownout gpu check")
    return 0


CHECK = r"""
echo "gpu: $(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>/dev/null | head -1 || true)"
echo "python: $(python3 -V 2>&1)"
python3 -c "import torch; print('torch:', torch.__version__, 'cuda', torch.version.cuda, 'available' if torch.cuda.is_available() else 'NOT available')" 2>/dev/null || echo "torch: not installed"
p=DIR; while [ ! -d "$p" ]; do p=$(dirname "$p"); done
echo "disk: $(df -h "$p" | awk 'NR==2 {print $4 " free of " $2}')"
echo "ram: $(awk '/MemTotal/ {printf "%.0f GiB", $2/1048576}' /proc/meminfo 2>/dev/null)"
echo "setup: $([ -f DIR/.gpu_env ] && echo done || echo 'not run (brownout gpu setup)')"
echo "push: $(cat DIR/.brownout_push.json 2>/dev/null | tr -d '\n ' || echo none)"
"""


def cmd_check(a):
    t = load_target()
    out = ssh(t, CHECK.replace("DIR", q(t["dir"])), capture=True)
    text = out.stdout.decode(errors="replace")
    print("".join(f"  {line}\n" for line in text.splitlines()), end="")
    if out.returncode:
        print(out.stderr.decode(errors="replace").strip(), file=sys.stderr)
        return out.returncode
    gpu = re.search(r"^gpu: (.*)$", text, re.M)
    gpu = gpu.group(1).strip() if gpu else ""
    want = a.want or t.get("gpu")
    problems = []
    if not gpu:
        problems.append("no NVIDIA GPU visible (nvidia-smi gave nothing)")
    elif want and want.lower() not in gpu.lower():
        problems.append(f"expected {want}, got {gpu}")
    pushed = re.search(r'"sha":"([^"]+)"', text)
    sha, dirty = commit()
    if not pushed:
        problems.append("the repo is not on the box yet: brownout gpu push")
    elif pushed.group(1) != sha or '"dirty":true' in text or dirty:
        print(f"  note: the box has {pushed.group(1)}, this machine has {sha}{' (dirty)' if dirty else ''}: "
              "push again if you changed code")
    for p in problems:
        print(f"  PROBLEM: {p}")
    return 3 if problems else 0


def cmd_push(a):
    t = load_target()
    files, secret = repo_files(extra=a.with_paths)
    sha, dirty = commit()
    stamp = {"sha": sha, "dirty": dirty, "files": len(files), "pushed_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    buf = pack(ROOT, files, stamp)
    size = buf.seek(0, 2)
    buf.seek(0)
    d = q(t["dir"])
    print(f"  sending {len(files)} files ({size // 1024} KiB) at {sha}{' (dirty)' if dirty else ''} to {t['host']}:{t['dir']}")
    if secret:
        print(f"  left out (look like secrets): {', '.join(secret)}")
    out = ssh(t, f"mkdir -p {d} && tar -xzf - -C {d} && echo '  pushed'", stdin=buf)
    buf.close()
    return out.returncode


def start_job(t, command, name=None, env=()):
    name = name or time.strftime("%m%d-%H%M%S")
    if not JOB.match(name):
        raise GpuError(f"job names use letters, digits, . _ - only: {name!r}")
    exports = ""
    for item in env:
        key, sep, value = item.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise GpuError(f"--env takes KEY=VALUE: {item!r}")
        exports += f"export {key}={q(value)}; "
    d = q(t["dir"])
    inner = (f"cd {d} && if [ -f .gpu_env ]; then . ./.gpu_env; fi; export PYTHONPATH={d}:${{PYTHONPATH:-}} "
             f"PYTHONUNBUFFERED=1; {exports}{command}")
    wrapper = f"({inner}); echo $? > .gpu_jobs/{name}.exit"
    script = "\n".join([
        f"cd {d} || exit 1",
        "mkdir -p .gpu_jobs",
        f"if [ -e .gpu_jobs/{name}.log ]; then echo 'job {name} already exists' >&2; exit 3; fi",
        "S=$(command -v setsid || true)",                   # own process group, so `kill` stops all of it
        f"nohup $S bash -c {q(wrapper)} > .gpu_jobs/{name}.log 2>&1 < /dev/null &",
        f"echo $! > .gpu_jobs/{name}.pid",
    ])
    out = ssh(t, script)
    if out.returncode:
        return out.returncode, name
    sha, dirty = commit()
    masked = [f"{k}=***" if SECRET_KEY.search(k) else f"{k}={v}" for k, _, v in (e.partition("=") for e in env)]
    os.makedirs(state_dir(), exist_ok=True)
    with open(os.path.join(state_dir(), "jobs.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"job": name, "host": t["host"], "dir": t["dir"], "sha": sha, "dirty": dirty,
                            "env": masked, "command": command, "started_at": time.strftime("%Y-%m-%dT%H:%M:%S")}) + "\n")
    print(f"  started job {name} on {t['host']}  (log: {t['dir']}/.gpu_jobs/{name}.log)")
    return 0, name


def as_command(words):
    words = words[1:] if words[:1] == ["--"] else words
    if not words:
        raise GpuError("nothing to run: brownout gpu run [--name N] [--env K=V] -- <command>")
    return words[0] if len(words) == 1 else shlex.join(words)


def cmd_run(a):
    t = load_target()
    code, name = start_job(t, as_command(a.command), a.name, a.env)
    if code or a.no_follow:
        return code
    return follow(t, name)


def cmd_setup(a):
    t = load_target()
    code, name = start_job(t, "bash tools/gpu_setup.sh" + "".join(" " + q(x) for x in a.extras),
                           a.name or "setup-" + time.strftime("%m%d-%H%M%S"))
    return code or follow(t, name)


def follow(t, name, lines=50):
    d = q(t["dir"])
    tail = (f"cd {d}/.gpu_jobs && pid=$(cat {name}.pid 2>/dev/null); "
            f"if [ -f {name}.exit ] || [ -z \"$pid\" ]; then tail -n {lines} {name}.log; "
            f"else tail -n {lines} -f --pid=$pid {name}.log; fi; "
            f"[ -f {name}.exit ] && echo \"[job {name} finished: exit $(cat {name}.exit)]\" || true")
    try:
        return ssh(t, tail).returncode
    except KeyboardInterrupt:
        print(f"\n  stopped following; the job keeps running. Later: brownout gpu logs {name} -f")
        return 0


def cmd_logs(a):
    t = load_target()
    name = job_name(a.job)
    if a.follow:
        return follow(t, name, a.lines)
    return ssh(t, f"tail -n {a.lines} {q(t['dir'])}/.gpu_jobs/{name}.log").returncode


JOBS = r"""
cd DIR/.gpu_jobs 2>/dev/null || { echo "no jobs yet"; exit 0; }
for f in *.log; do
  [ -e "$f" ] || continue; n=${f%.log}
  if [ -f "$n.exit" ]; then s="exit $(cat "$n.exit")"
  elif kill -0 "$(cat "$n.pid" 2>/dev/null)" 2>/dev/null; then s=running
  else s="gone (runtime restarted?)"; fi
  printf '  %-22s %-28s %s\n' "$n" "$s" "$(tail -n 1 "$f" | cut -c1-90)"
done
"""


def cmd_jobs(a):
    t = load_target()
    return ssh(t, JOBS.replace("DIR", q(t["dir"]))).returncode


def cmd_kill(a):
    t = load_target()
    name = job_name(a.job)
    script = (f"cd {q(t['dir'])}/.gpu_jobs && pid=$(cat {name}.pid) && "
              f"{{ kill -TERM -- -$pid 2>/dev/null || kill -TERM $pid; }} && echo '  sent TERM to job {name}'")
    return ssh(t, script).returncode


def cmd_pull(a):
    t = load_target()
    src = a.path if a.path.startswith("/") else posixpath.join(t["dir"], a.path)
    src = posixpath.normpath(src)
    name = a.name or f"{posixpath.basename(src)}-{time.strftime('%m%d-%H%M')}"
    if not JOB.match(name):
        raise GpuError(f"--as takes a plain folder name: {name!r}")
    dest = os.path.join(ROOT, "runs", "gpu", name)
    if os.path.exists(dest):
        raise GpuError(f"{dest} exists; saved runs are records, so pick another name with --as")
    s = q(src)
    script = (f"if [ -d {s} ]; then tar -C {s} -czf - .; elif [ -f {s} ]; then "
              f"tar -C {q(posixpath.dirname(src))} -czf - {q(posixpath.basename(src))}; "
              f"else echo {q('no such path on the box: ' + src)} >&2; exit 2; fi")
    args = ssh_base() + SSH_OPTS + [t["host"], script]
    os.makedirs(dest)
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        try:
            with tarfile.open(fileobj=proc.stdout, mode="r|gz") as tar:
                tar.extractall(dest, filter="data")          # no absolute paths, no .., no device files
        except tarfile.ReadError:
            pass                                             # nothing came: the remote side said why
    code = proc.returncode
    if code:
        if not os.listdir(dest):
            os.rmdir(dest)
        return code
    n = sum(len(files) for _, _, files in os.walk(dest))
    print(f"  pulled {n} files into {dest}")
    return 0


def cmd_shell(a):
    t = load_target()
    return subprocess.call(ssh_base() + SSH_OPTS + ["-t", t["host"],
                           f"cd {q(t['dir'])} 2>/dev/null; if [ -f .gpu_env ]; then . ./.gpu_env; fi; exec bash -l"])


def job_name(name):
    if not JOB.match(name):
        raise GpuError(f"not a job name: {name!r} (see brownout gpu jobs)")
    return name


def main(argv=None):
    p = argparse.ArgumentParser(prog="brownout gpu", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("use", help="set the ssh host alias")
    s.add_argument("host")
    s.add_argument("--dir", default=DEFAULT_DIR, help=f"repo folder on the box (default {DEFAULT_DIR})")
    s.add_argument("--gpu", help="GPU name `check` expects, e.g. A100")
    s = sub.add_parser("check", help="GPU, Python, torch, disk, pushed commit")
    s.add_argument("--want", help="GPU name to expect (default: the one given to `use`)")
    s = sub.add_parser("push", help="copy the repo to the box")
    s.add_argument("--with", dest="with_paths", action="append", default=[], help="also send this git-ignored path")
    s = sub.add_parser("setup", help="run tools/gpu_setup.sh on the box")
    s.add_argument("extras", nargs="*", help="e.g. verl")
    s.add_argument("--name")
    s = sub.add_parser("run", help="start a detached job and follow its log")
    s.add_argument("--name", help="job name (default MMDD-HHMMSS)")
    s.add_argument("--env", action="append", default=[], help="KEY=VALUE for this job")
    s.add_argument("--no-follow", action="store_true")
    s.add_argument("command", nargs=argparse.REMAINDER)
    sub.add_parser("jobs", help="jobs on the box and their state")
    for name in ("logs", "kill"):
        s = sub.add_parser(name)
        s.add_argument("job")
        if name == "logs":
            s.add_argument("-f", "--follow", action="store_true")
            s.add_argument("-n", "--lines", type=int, default=50)
    s = sub.add_parser("pull", help="copy a file or folder from the box into runs/gpu/")
    s.add_argument("path", help="relative to the repo folder on the box, or absolute")
    s.add_argument("--as", dest="name", help="folder name under runs/gpu/")
    sub.add_parser("shell", help="interactive shell in the repo folder")
    a = p.parse_args(argv)
    try:
        return globals()["cmd_" + a.cmd](a)
    except GpuError as e:
        print(f"  {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
