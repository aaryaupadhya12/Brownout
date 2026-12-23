"""Run Brownout on a rented GPU over SSH: a Colab A100 (through the Colab CLI), or any Linux box you can `ssh` into.

    Setup and health (local; full walkthrough in Docs/COLAB_GPU.md)
    brownout gpu doctor                         # WSL, Colab CLI, key, ~/.ssh/config, agent, target: what is missing
    brownout gpu ssh-config [--session brownout] # print the ~/.ssh/config block for a Colab runtime
    brownout gpu use colab-a100 [--gpu A100]    # the ssh host alias to use (saved in logs/gpu/)
    brownout gpu colab sessions|status|usage|version   # read-only Colab CLI: runtimes, compute units, burn rate
    brownout gpu version                        # adapter and Colab CLI versions

    Work on the box (each command is one ssh connection, opened and closed)
    brownout gpu check                          # GPU, memory, Python, torch, disk; commit and adapter on the box
    brownout gpu push [--with data/verl/x]      # send the code jobs need (src, train, tools, ...); never secrets
    brownout gpu setup [verl]                   # once per runtime: tools/gpu_setup.sh, as a job
    brownout gpu run [--pull runs/x] -- python -m train.verl_bridge.check_template Qwen/Qwen3-4B
    brownout gpu jobs | logs <job> [-f] | kill <job>
    brownout gpu pull runs/train-smoke          # into runs/gpu/<name>/, sha256-verified; never over a folder
    brownout gpu shell                          # an interactive shell in the repo folder

    Telemetry
    brownout gpu top [--watch 5]                # live: GPU util, memory, temp, power, processes, host, jobs
    brownout gpu stats <job> [--local]          # a job's GPU and host telemetry, summarized, with warnings

Jobs run detached (nohup) and write <repo>/.gpu_jobs/<job>.log, .pid and .exit on the box, so a dropped
connection does not stop them. Every job also samples nvidia-smi (.gpu.csv) and the host (.host.csv) every
--sample seconds while it runs; `run` and `stats` copy both to logs/gpu/telemetry/ on this machine.

Colab allows a limited number of SSH connections per runtime (a second may get HTTP 429), so every command
here opens one connection, finishes, and closes it. Copying goes through it as a tar stream (no scp/rsync).
Colab deletes the runtime's files when it ends: `pull` results before you stop it.

What is sent: only the folders jobs need (PUSH_DIRS, PUSH_FILES; Brownout is closed source, so no docs,
research, site or bibles), minus anything that looks like a secret (.env, *.pem, keys). API keys stay on this
machine. Every push, job and telemetry file is stamped with this adapter's VERSION; every job is logged
locally in logs/gpu/jobs.jsonl with the commit it ran (secret-looking values masked).
Standard library only; uses the system `ssh` (set BROWNOUT_SSH to use another binary).
"""

import argparse
import hashlib
import io
import json
import os
import posixpath
import re
import shlex
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time

VERSION = "1.1.0"                                  # the gpu-ssh-adapter case version (configs/prod_cases.json)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(ROOT, "logs", "gpu")
DEFAULT_DIR = "/content/brownout"                 # Colab's working folder; any absolute path works elsewhere
SSH_OPTS = ["-o", "BatchMode=yes",                # never hang on a password prompt
            "-o", "ConnectTimeout=90",            # Colab's proxy can take a while to connect
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]
SECRET = re.compile(r"(^|/)(\.env|[^/]*\.env|raw_call\.py|id_(rsa|ed25519|ecdsa)[^/]*|[^/]*\.(pem|key|p12|pfx))$")
SKIP_TOP = {".git", ".venv", "runs", "data", "logs", "node_modules"}
PUSH_DIRS = {"src", "train", "tools", "configs", "experiments", "tests", "Clients", "splits"}
PUSH_FILES = {"requirements.txt", "LICENSE"}
SECRET_KEY = re.compile(r"TOKEN|KEY|SECRET|PASSWORD", re.I)
JOB = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

# nvidia-smi --query-gpu fields sampled for every job (nvidia-smi --help-query-gpu). The clock-event field was
# renamed in newer drivers, so the sampler tries both and falls back to the base list.
GPU_FIELDS = ["timestamp", "index", "name", "utilization.gpu", "utilization.memory", "memory.used", "memory.total",
              "temperature.gpu", "power.draw", "power.limit", "clocks.sm", "clocks.max.sm", "pstate"]
REASON_FIELDS = ["clocks_event_reasons.active", "clocks_throttle_reasons.active"]
HOST_FIELDS = ["epoch", "load1", "mem_avail_kib", "mem_total_kib", "disk_avail_kib"]
REASONS = {0x2: "application clocks", 0x4: "software power cap", 0x8: "hardware slowdown", 0x10: "sync boost",
           0x20: "software thermal", 0x40: "hardware thermal", 0x80: "hardware power brake", 0x100: "display clock"}
DEFAULT_SAMPLE = 5                                 # seconds between telemetry samples

WSL_DISTRO = os.environ.get("BROWNOUT_WSL_DISTRO", "Ubuntu")
COLAB_READONLY = ("sessions", "status", "usage", "version")
DEFAULT_KEY = os.path.join("~", ".ssh", "colab_brownout")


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
        print("  ssh could not connect (exit 255). Is the runtime up (brownout gpu colab sessions)? Colab limits "
              "SSH connections per runtime: close other ssh windows to it. Setup problems: brownout gpu doctor",
              file=sys.stderr)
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


def run_quiet(argv, timeout=60):
    """(exit code, text) of a local command; never raises. wsl.exe answers in UTF-16, so decode that too."""
    try:
        out = subprocess.run(argv, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)
    raw = out.stdout + out.stderr
    text = raw.decode("utf-16-le", errors="replace") if raw[1:2] == b"\x00" else raw.decode(errors="replace")
    return out.returncode, text.replace("\x00", "").strip()


# ---------------------------------------------------------------- files

def repo_files(root=None, extra=()):
    """(files to send, secret-looking files left out). Paths are relative, with forward slashes."""
    root = root or ROOT
    listed = git("ls-files", "-co", "--exclude-standard", "-z") if root == ROOT else ""
    files = [f for f in listed.split("\0") if f] if listed else list(walk(root, ""))
    files = [f for f in files if f.split("/")[0] not in SKIP_TOP and pushable(f)]
    for path in extra:
        rel = os.path.relpath(os.path.join(root, path), root).replace("\\", "/")
        if rel.startswith(".."):
            raise GpuError(f"--with must be inside the repo: {path}")
        files += [rel] if os.path.isfile(os.path.join(root, rel)) else list(walk(root, rel))
    files = sorted({f for f in files if os.path.isfile(os.path.join(root, f))})
    secret = [f for f in files if SECRET.search(f)]
    return [f for f in files if not SECRET.search(f)], secret


def pushable(path):
    """Only what jobs need goes to the box (closed source): PUSH_DIRS and PUSH_FILES. --with adds more."""
    return path.split("/")[0] in PUSH_DIRS or path in PUSH_FILES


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


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def parse_manifest(text):
    """`sha256sum` output -> {relative path: hash}."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^\\?([0-9a-f]{64}) [ *](.+)$", line.strip())
        if m:
            out[m.group(2)[2:] if m.group(2).startswith("./") else m.group(2)] = m.group(1)
    return out


def verify_pull(dest, manifest):
    """Compare a pulled folder with the box's sha256 manifest: (ok paths, missing paths, changed paths)."""
    ok, missing, changed = [], [], []
    for rel, digest in sorted(manifest.items()):
        path = os.path.join(dest, *rel.split("/"))
        if not os.path.isfile(path):
            missing.append(rel)
        elif sha256_file(path) != digest:
            changed.append(rel)
        else:
            ok.append(rel)
    return ok, missing, changed


# ---------------------------------------------------------------- Colab CLI and local setup

def colab_argv(args):
    """The Colab CLI is Linux/macOS only: on Windows it runs inside WSL. Arguments go through as argv, unquoted."""
    if os.name == "nt":
        return ["wsl.exe", "-d", WSL_DISTRO, "--exec", "bash", "-lc", 'exec colab "$@"', "colab", *args]
    return ["colab", *args]


def wsl_path(path):
    """C:\\Users\\x\\.ssh\\k.pub -> /mnt/c/Users/x/.ssh/k.pub"""
    path = os.path.abspath(path).replace("\\", "/")
    return f"/mnt/{path[0].lower()}{path[2:]}" if path[1:2] == ":" else path


def ssh_config_text(host, session, key, colab_path, distro=WSL_DISTRO, windows=None):
    windows = os.name == "nt" if windows is None else windows
    check_target({"host": host, "dir": "/"})
    if not JOB.match(session):
        raise GpuError(f"session names use letters, digits, . _ - only: {session!r}")
    pub = key + ".pub"
    if windows:
        proxy = f"C:\\Windows\\System32\\wsl.exe -d {distro} --exec {colab_path} ssh --proxy-mode -s {session} -i {wsl_path(pub)}"
    else:
        proxy = f"{colab_path} ssh --proxy-mode -s {session} -i {pub}"
    ident = f'"{key}"' if " " in key else key
    return "\n".join([
        f"# Brownout: Colab runtime '{session}' through the Colab CLI (brownout gpu ssh-config, adapter {VERSION}).",
        "# No --rm: every `brownout gpu` command opens and closes one connection, and the runtime must outlive it.",
        f"Host {host}",
        f"  ProxyCommand {proxy}",
        "  User root",
        f"  IdentityFile {ident}",
        "  IdentitiesOnly yes",
        "  # Every Colab runtime is a new machine with a new host key, so there is nothing to pin. The connection",
        "  # itself is Google's authenticated WebSocket (your `colab login`). These two lines apply to this Host only.",
        "  StrictHostKeyChecking no",
        "  UserKnownHostsFile /dev/null",
        "  LogLevel ERROR",
        "",
    ])


def find_colab():
    if os.name == "nt":
        code, out = run_quiet(["wsl.exe", "-d", WSL_DISTRO, "--exec", "bash", "-lc", "command -v colab"])
    else:
        code, out = run_quiet(["sh", "-c", "command -v colab"])
    return out.splitlines()[-1].strip() if code == 0 and out else None


def ssh_options(host):
    """`ssh -G host`: the resolved client config, without connecting."""
    code, out = run_quiet(ssh_base() + ["-G", host])
    opts = {}
    for line in out.splitlines() if code == 0 else []:
        k, _, v = line.partition(" ")
        opts.setdefault(k.lower(), []).append(v.strip())
    return opts


def key_problem(key):
    """None if `key` is a usable ed25519/ecdsa key pair, else what is wrong (Colab rejects RSA)."""
    key = os.path.expanduser(key)
    if not os.path.isfile(key) or not os.path.isfile(key + ".pub"):
        return f"no key pair at {key}(.pub): ssh-keygen -t ed25519 -f {key}"
    with open(key + ".pub", encoding="utf-8", errors="replace") as f:
        kind = f.read().split(" ", 1)[0]
    if kind not in ("ssh-ed25519",) and not kind.startswith("ecdsa-"):
        return f"{key}.pub is {kind or 'unreadable'}; Colab accepts only ed25519 or ecdsa keys"
    return None


# ---------------------------------------------------------------- commands: setup and health

def cmd_use(a):
    t = check_target({"host": a.host, "dir": a.dir, "gpu": a.gpu})
    os.makedirs(state_dir(), exist_ok=True)
    with open(os.path.join(state_dir(), "target.json"), "w", encoding="utf-8") as f:
        json.dump(t, f, indent=1)
    print(f"  GPU host: {t['host']}  folder: {t['dir']}" + (f"  expects: {t['gpu']}" if t.get("gpu") else ""))
    print("  next: brownout gpu doctor, then brownout gpu check")
    return 0


def cmd_ssh_config(a):
    key = os.path.expanduser(a.key)
    colab = a.colab or find_colab()
    text = ssh_config_text(a.host, a.session, key,
                           colab or "<path from: wsl -d Ubuntu --exec bash -lc 'command -v colab'>")
    print(text)
    print(f"  # Add the block above to {os.path.join(os.path.expanduser('~'), '.ssh', 'config')}, then: "
          f"brownout gpu use {a.host} --gpu A100 && brownout gpu doctor", file=sys.stderr)
    if not colab:
        print("  # The Colab CLI was not found, so the ProxyCommand has a placeholder (see Docs/COLAB_GPU.md).",
              file=sys.stderr)
        return 3
    return 0


def cmd_doctor(a):
    results = []

    def note(level, what, detail=""):
        results.append(level)
        print(f"  [{level:^4}] {what}" + (f": {detail}" if detail else ""))

    print(f"  brownout gpu {VERSION}")
    if os.name == "nt":
        code, out = run_quiet(["wsl.exe", "-l", "-q"])
        distros = [d.strip() for d in out.splitlines() if d.strip()] if code == 0 else []
        if WSL_DISTRO in distros:
            note("ok", "WSL", f"{WSL_DISTRO} installed")
        else:
            note("FAIL", "WSL", f"no {WSL_DISTRO} distro: wsl --install -d {WSL_DISTRO} (admin, then reboot)")
    code, out = run_quiet(colab_argv(["version"]))
    if code == 0:
        note("ok", "Colab CLI", out.splitlines()[-1] if out else "found")
    else:
        note("FAIL", "Colab CLI", "not found: in WSL, `uv tool install google-colab-cli`, then `colab login`")
    problem = key_problem(a.key)
    note("FAIL" if problem else "ok", "ssh key", problem or os.path.expanduser(a.key))
    try:
        t = load_target()
        note("ok", "target", f"{t['host']} {t['dir']}" + (f" expects {t['gpu']}" if t.get("gpu") else ""))
    except GpuError as e:
        t = None
        note("FAIL", "target", f"{e} (e.g. brownout gpu use colab-a100 --gpu A100)")
    if t:
        opts = ssh_options(t["host"])
        proxy = " ".join(opts.get("proxycommand", []))
        if "colab" in proxy and "--proxy-mode" in proxy:
            note("FAIL" if "--rm" in proxy.split() else "ok", "ssh config",
                 "ProxyCommand has --rm: the runtime would stop after every command" if "--rm" in proxy.split()
                 else f"{t['host']} goes through `colab ssh --proxy-mode`")
        elif proxy and proxy != "none":
            note("warn", "ssh config", f"{t['host']} has a ProxyCommand that is not the Colab CLI (fine for other boxes)")
        else:
            note("FAIL", "ssh config", f"no ProxyCommand for {t['host']}: brownout gpu ssh-config >> ~/.ssh/config")
        if opts.get("identitiesonly", ["no"])[0] != "yes":
            note("warn", "ssh config", "IdentitiesOnly is not yes: ssh may offer other keys")
    code, out = run_quiet(["ssh-add", "-l"])
    if code == 0:
        note("ok", "ssh-agent", f"{len(out.splitlines())} key(s) loaded")
    else:
        note("warn", "ssh-agent", "no keys loaded (fine without a passphrase; with one: start the ssh-agent "
             "service and `ssh-add ~/.ssh/colab_brownout`, since jobs cannot answer a prompt)")
    code, out = run_quiet(colab_argv(["sessions"]))
    if code == 0:
        lines = [x for x in out.splitlines() if x.strip()]
        note("ok" if lines else "warn", "runtimes", "; ".join(lines[:3]) if lines else
             "none running: wsl -d Ubuntu -- colab new -s brownout --gpu A100 (costs compute units)")
    fails = results.count("FAIL")
    print(f"  {fails} problem(s)" + ("; see Docs/COLAB_GPU.md" if fails else "; next: brownout gpu check"))
    return 3 if fails else 0


def cmd_colab(a):
    if not a.args or a.args[0] not in COLAB_READONLY:
        raise GpuError(f"only read-only Colab commands go through here ({', '.join(COLAB_READONLY)}). Start and "
                       f"stop runtimes yourself: wsl -d {WSL_DISTRO} -- colab new -s brownout --gpu A100 / colab stop")
    return subprocess.call(colab_argv(a.args))


def cmd_version(a):
    code, out = run_quiet(colab_argv(["version"]))
    print(f"  brownout gpu adapter {VERSION}")
    print(f"  colab CLI: {out.splitlines()[-1] if code == 0 and out else 'not found (brownout gpu doctor)'}")
    return 0


# ---------------------------------------------------------------- commands: work on the box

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
    adapter = re.search(r'"adapter":"([^"]+)"', text)
    sha, dirty = commit()
    if not pushed:
        problems.append("the repo is not on the box yet: brownout gpu push")
    elif pushed.group(1) != sha or '"dirty":true' in text or dirty:
        print(f"  note: the box has {pushed.group(1)}, this machine has {sha}{' (dirty)' if dirty else ''}: "
              "push again if you changed code")
    if pushed and (adapter.group(1) if adapter else "1.0.0") != VERSION:
        print(f"  note: the box was pushed by adapter {adapter.group(1) if adapter else '1.0.0 or older'}, "
              f"this is {VERSION}: push again")
    for p in problems:
        print(f"  PROBLEM: {p}")
    return 3 if problems else 0


def cmd_push(a):
    t = load_target()
    files, secret = repo_files(extra=a.with_paths)
    sha, dirty = commit()
    stamp = {"sha": sha, "dirty": dirty, "files": len(files), "adapter": VERSION,
             "pushed_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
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


def sampler(name, every):
    """Shell that starts the job's telemetry: nvidia-smi into <job>.gpu.csv, /proc into <job>.host.csv."""
    base = ",".join(GPU_FIELDS)
    tries = [f"{base},{r}" for r in REASON_FIELDS]
    pick = " || ".join(f"{{ F={f}; nvidia-smi --query-gpu=$F --format=csv,noheader,nounits >/dev/null 2>&1; }}"
                       for f in tries) + f" || F={base}"
    head = f"# brownout-gpu {VERSION} every={every} fields="
    g, h = f".gpu_jobs/{name}.gpu.csv", f".gpu_jobs/{name}.host.csv"
    return "\n".join([
        "T=; S=",
        "if command -v nvidia-smi >/dev/null 2>&1; then",
        f"  {pick}",
        f'  echo "{head}$F" > {g}',
        f"  nvidia-smi --query-gpu=$F --format=csv,noheader,nounits -l {every} >> {g} 2>/dev/null & T=$!",
        "fi",
        f'echo "{head}{",".join(HOST_FIELDS)}" > {h}',
        "( while :; do echo \"$(date +%s),$(cut -d' ' -f1 /proc/loadavg 2>/dev/null),"
        "$(awk '/MemAvailable/{a=$2} /MemFree/{f=$2} /MemTotal/{t=$2} END{if(a==\"\")a=f; print a\",\"t}' /proc/meminfo 2>/dev/null),"
        f"$(df -k . 2>/dev/null | awk 'NR==2{{print $4}}')\" >> {h}; sleep {every}; done ) & S=$!",
    ])


def start_job(t, command, name=None, env=(), sample=DEFAULT_SAMPLE):
    name = name or time.strftime("%m%d-%H%M%S")
    if not JOB.match(name):
        raise GpuError(f"job names use letters, digits, . _ - only: {name!r}")
    if not isinstance(sample, int) or sample < 0:
        raise GpuError(f"--sample takes whole seconds (0 = no telemetry): {sample!r}")
    exports = ""
    for item in env:
        key, sep, value = item.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise GpuError(f"--env takes KEY=VALUE: {item!r}")
        exports += f"export {key}={q(value)}; "
    d = q(t["dir"])
    inner = (f"cd {d} && if [ -f .gpu_env ]; then . ./.gpu_env; fi; export PYTHONPATH={d}:${{PYTHONPATH:-}} "
             f"PYTHONUNBUFFERED=1; {exports}{command}")
    telemetry = sampler(name, sample) + "\n" if sample else "T=; S=\n"
    wrapper = f"{telemetry}({inner}); rc=$?; kill $T $S 2>/dev/null; echo $rc > .gpu_jobs/{name}.exit"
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
                            "adapter": VERSION, "telemetry_every": sample, "env": masked, "command": command,
                            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S")}) + "\n")
    print(f"  started job {name} on {t['host']}  (log: {t['dir']}/.gpu_jobs/{name}.log"
          + (f"; telemetry every {sample}s)" if sample else "; no telemetry)"))
    return 0, name


def as_command(words):
    words = words[1:] if words[:1] == ["--"] else words
    if not words:
        raise GpuError("nothing to run: brownout gpu run [--name N] [--env K=V] -- <command>")
    return words[0] if len(words) == 1 else shlex.join(words)


def cmd_run(a):
    t = load_target()
    code, name = start_job(t, as_command(a.command), a.name, a.env, a.sample)
    if code or a.no_follow:
        return code
    code = follow(t, name)
    tel = fetch_telemetry(t, name)
    if tel.get("exit") is None:
        print(f"  job {name} is still running: brownout gpu logs {name} -f, then brownout gpu stats {name}"
              + (f" and brownout gpu pull {a.pull}" if a.pull else ""))
        return code
    if a.sample:
        print_summary(name, summarize(tel.get("gpu", ""), tel.get("host", "")))
    if a.pull:
        pulled = pull(t, a.pull, a.pull_as)
        return pulled or tel["exit"]
    return tel["exit"]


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
    return pull(load_target(), a.path, a.name)


def pull(t, path, name=None):
    """Copy a file or folder from the box into runs/gpu/<name>/, then check every file against the box's sha256."""
    src = path if path.startswith("/") else posixpath.join(t["dir"], path)
    src = posixpath.normpath(src)
    name = name or f"{posixpath.basename(src)}-{time.strftime('%m%d-%H%M')}"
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
    sums = ssh(t, f"if [ -d {s} ]; then cd {s} && find . -type f -print0 | xargs -0 -r sha256sum; "
                  f"else cd {q(posixpath.dirname(src))} && sha256sum {q(posixpath.basename(src))}; fi", capture=True)
    manifest = parse_manifest(sums.stdout.decode(errors="replace")) if sums.returncode == 0 else {}
    ok, missing, changed = verify_pull(dest, manifest)
    record = {"name": name, "src": src, "host": t["host"], "files": n, "verified": len(ok),
              "missing": missing, "changed": changed, "adapter": VERSION, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    os.makedirs(state_dir(), exist_ok=True)
    with open(os.path.join(state_dir(), "pulls.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")
    if not manifest:
        print(f"  pulled {n} files into {dest}  (NOT verified: the box gave no sha256 list)")
        return 0
    if missing or changed:
        print(f"  pulled {n} files into {dest}, but {len(changed)} differ from the box and {len(missing)} are "
              f"missing: {', '.join((changed + missing)[:5])}. Were they still being written? Pull again under "
              "another --as name once the job has finished.")
        return 4
    print(f"  pulled {n} files into {dest}  (sha256 verified: {len(ok)}/{len(manifest)})")
    return 0


def cmd_shell(a):
    t = load_target()
    return subprocess.call(ssh_base() + SSH_OPTS + ["-t", t["host"],
                           f"cd {q(t['dir'])} 2>/dev/null; if [ -f .gpu_env ]; then . ./.gpu_env; fi; exec bash -l"])


def job_name(name):
    if not JOB.match(name):
        raise GpuError(f"not a job name: {name!r} (see brownout gpu jobs)")
    return name


# ---------------------------------------------------------------- telemetry

def fetch_telemetry(t, name):
    """Copy a job's telemetry and exit code from the box into logs/gpu/telemetry/. {'gpu', 'host', 'exit'}"""
    name = job_name(name)
    out = ssh(t, f"cd {q(t['dir'])}/.gpu_jobs 2>/dev/null || exit 0; for f in {name}.gpu.csv {name}.host.csv "
                 f"{name}.exit; do echo \"=== $f\"; cat \"$f\" 2>/dev/null; done", capture=True)
    parts, key = {}, None
    for line in out.stdout.decode(errors="replace").splitlines():
        m = re.match(rf"^=== {re.escape(name)}\.(gpu\.csv|host\.csv|exit)$", line)
        if m:
            key = m.group(1)
            parts[key] = []
        elif key:
            parts[key].append(line)
    tel = {"gpu": "\n".join(parts.get("gpu.csv", [])), "host": "\n".join(parts.get("host.csv", []))}
    code = "".join(parts.get("exit", [])).strip()
    tel["exit"] = int(code) if code.lstrip("-").isdigit() else None
    folder = os.path.join(state_dir(), "telemetry")
    os.makedirs(folder, exist_ok=True)
    for kind in ("gpu", "host"):
        if tel[kind]:
            with open(os.path.join(folder, f"{name}.{kind}.csv"), "w", encoding="utf-8", newline="\n") as f:
                f.write(tel[kind] + "\n")
    return tel


def read_csv(text):
    """Telemetry text -> (meta, rows): meta from the '# brownout-gpu <version> every=<s> fields=a,b' line."""
    meta, rows, fields = {}, [], []
    for line in text.splitlines():
        if line.startswith("# brownout-gpu"):
            m = re.match(r"# brownout-gpu (\S+) every=(\d+) fields=(.*)$", line)
            if m:
                meta = {"adapter": m.group(1), "every": int(m.group(2))}
                fields = m.group(3).split(",")
        elif line.strip() and fields:
            values = [v.strip() for v in line.split(",")]
            if len(values) == len(fields):
                rows.append(dict(zip(fields, values)))
    return meta, rows


def num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def summarize(gpu_text, host_text):
    """A job's telemetry -> per-GPU and host figures plus plain-language warnings."""
    meta, rows = read_csv(gpu_text)
    hmeta, hrows = read_csv(host_text)
    every = meta.get("every") or hmeta.get("every") or DEFAULT_SAMPLE
    s = {"adapter": meta.get("adapter") or hmeta.get("adapter"), "every": every, "gpus": [], "host": {},
         "warnings": []}
    stamps = []
    for r in rows:
        try:
            stamps.append(time.mktime(time.strptime(r.get("timestamp", "").split(".")[0], "%Y/%m/%d %H:%M:%S")))
        except ValueError:
            pass
    epochs = [num(r.get("epoch")) for r in hrows if num(r.get("epoch")) is not None]
    span = (max(stamps) - min(stamps)) if len(stamps) > 1 else (max(epochs) - min(epochs)) if len(epochs) > 1 else 0
    s["seconds"] = round(span + every) if (rows or hrows) else 0
    for idx in sorted({r.get("index", "0") for r in rows}):
        rs = [r for r in rows if r.get("index", "0") == idx]
        util = [v for v in (num(r.get("utilization.gpu")) for r in rs) if v is not None]
        used = [v for v in (num(r.get("memory.used")) for r in rs) if v is not None]
        total = next((v for v in (num(r.get("memory.total")) for r in rs) if v), None)
        temp = [v for v in (num(r.get("temperature.gpu")) for r in rs) if v is not None]
        power = [v for v in (num(r.get("power.draw")) for r in rs) if v is not None]
        limit = next((v for v in (num(r.get("power.limit")) for r in rs) if v), None)
        reasons = 0
        for r in rs:
            raw = r.get("clocks_event_reasons.active") or r.get("clocks_throttle_reasons.active") or ""
            try:
                reasons |= int(raw, 16)
            except ValueError:
                pass
        g = {"index": idx, "name": rs[0].get("name", "?"), "samples": len(rs),
             "util_mean": round(statistics.fmean(util), 1) if util else None,
             "util_p50": statistics.median(util) if util else None, "util_max": max(util) if util else None,
             "idle_share": round(sum(1 for v in util if v < 10) / len(util), 3) if util else None,
             "mem_peak_mib": max(used) if used else None, "mem_total_mib": total,
             "temp_max": max(temp) if temp else None,
             "power_mean": round(statistics.fmean(power), 1) if power else None,
             "power_max": max(power) if power else None, "power_limit": limit,
             "slowdowns": [label for bit, label in REASONS.items() if reasons & bit]}
        s["gpus"].append(g)
        if g["idle_share"] is not None and g["idle_share"] >= 0.5 and len(util) >= 3:
            s["warnings"].append(f"GPU {idx} was under 10% busy in {g['idle_share']:.0%} of samples: the job is "
                                 "probably waiting on CPU, disk, network or a download, not training")
        if total and used and max(used) / total >= 0.95:
            s["warnings"].append(f"GPU {idx} memory peaked at {max(used) / total:.0%}: close to out-of-memory")
        if temp and max(temp) >= 85:
            s["warnings"].append(f"GPU {idx} reached {max(temp):.0f} C")
        bad = [x for x in g["slowdowns"] if x not in ("application clocks", "sync boost", "display clock")]
        if bad:
            s["warnings"].append(f"GPU {idx} slowed itself down ({', '.join(bad)})")
    if hrows:
        load = [v for v in (num(r.get("load1")) for r in hrows) if v is not None]
        avail = [v for v in (num(r.get("mem_avail_kib")) for r in hrows) if v is not None]
        mtotal = next((v for v in (num(r.get("mem_total_kib")) for r in hrows) if v), None)
        disk = [v for v in (num(r.get("disk_avail_kib")) for r in hrows) if v is not None]
        s["host"] = {"samples": len(hrows), "load_max": max(load) if load else None,
                     "ram_peak_used_share": round(1 - min(avail) / mtotal, 3) if avail and mtotal else None,
                     "disk_min_free_gib": round(min(disk) / 1048576, 1) if disk else None}
        if s["host"]["ram_peak_used_share"] and s["host"]["ram_peak_used_share"] >= 0.9:
            s["warnings"].append(f"host RAM peaked at {s['host']['ram_peak_used_share']:.0%} used")
        if s["host"]["disk_min_free_gib"] is not None and s["host"]["disk_min_free_gib"] < 5:
            s["warnings"].append(f"disk got down to {s['host']['disk_min_free_gib']} GiB free")
    if not rows and not hrows:
        s["warnings"].append("no telemetry recorded (job run with --sample 0, or before adapter 1.1.0)")
    elif not rows:
        s["warnings"].append("no GPU samples: nvidia-smi was not found on the box")
    return s


def print_summary(name, s):
    print(f"  telemetry for {name}: {s['seconds']}s, a sample every {s['every']}s (adapter {s['adapter'] or '?'})")
    for g in s["gpus"]:
        gib = lambda mib: f"{mib / 1024:.1f}" if mib is not None else "?"      # noqa: E731
        print(f"    GPU {g['index']} {g['name']}: busy {g['util_mean']}% mean, {g['util_p50']}% median, "
              f"{g['util_max']}% max; memory peak {gib(g['mem_peak_mib'])}/{gib(g['mem_total_mib'])} GiB; "
              f"{g['temp_max']} C max; power {g['power_mean']} W mean, {g['power_max']}/{g['power_limit']} W max")
    h = s["host"]
    if h:
        ram = f"{h['ram_peak_used_share']:.0%}" if h.get("ram_peak_used_share") is not None else "?"
        print(f"    host: load {h['load_max']} max, RAM {ram} used at peak, {h['disk_min_free_gib']} GiB disk free at least")
    for w in s["warnings"]:
        print(f"    WARNING: {w}")
    if not s["warnings"]:
        print("    no warnings")


def cmd_stats(a):
    name = job_name(a.job)
    folder = os.path.join(state_dir(), "telemetry")
    if not a.local:
        fetch_telemetry(load_target(), name)
    texts = {}
    for kind in ("gpu", "host"):
        path = os.path.join(folder, f"{name}.{kind}.csv")
        texts[kind] = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    if not texts["gpu"] and not texts["host"]:
        raise GpuError(f"no telemetry for job {name} (on the box or in {folder})")
    s = summarize(texts["gpu"], texts["host"])
    if a.json:
        print(json.dumps(s, indent=1))
    else:
        print_summary(name, s)
        print(f"  raw samples: {folder}")
    return 0


TOP = r"""
frame() {
  echo "T,$(date '+%Y-%m-%d %H:%M:%S')"
  nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit,pstate --format=csv,noheader,nounits 2>/dev/null | sed 's/^/G,/'
  nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader,nounits 2>/dev/null | sed 's/^/P,/'
  p=DIR; while [ ! -d "$p" ]; do p=$(dirname "$p"); done
  echo "H,$(cut -d' ' -f1-3 /proc/loadavg 2>/dev/null | tr ' ' ','),$(awk '/MemTotal/{t=$2} /MemAvailable/{a=$2} /MemFree/{f=$2} END{if(a=="")a=f; print t","a}' /proc/meminfo 2>/dev/null),$(df -k "$p" | awk 'NR==2{print $2","$4}')"
  for f in DIR/.gpu_jobs/*.pid; do
    [ -e "$f" ] || continue; n=$(basename "$f" .pid)
    [ -f "DIR/.gpu_jobs/$n.exit" ] && continue
    kill -0 "$(cat "$f")" 2>/dev/null && echo "J,$n"
  done
  echo E
}
"""


def render_frame(lines, host=""):
    """The lines of one `top` frame -> printable text."""
    out, gib = [], lambda kib: f"{kib / 1048576:.1f}"
    for line in lines:
        kind, _, rest = line.partition(",")
        v = [x.strip() for x in rest.split(",")]
        if kind == "T":
            out.append(f"  {rest}   {host}   (brownout gpu {VERSION})")
        elif kind == "G" and len(v) >= 9:
            used, total = num(v[3]), num(v[4])
            share = f" ({used / total:.0%})" if used is not None and total else ""
            out.append(f"  GPU {v[0]} {v[1]}: busy {v[2]}%  memory {used / 1024 if used is not None else 0:.1f}/"
                       f"{(total or 0) / 1024:.1f} GiB{share}  {v[5]} C  {v[6]}/{v[7]} W  {v[8]}")
        elif kind == "P" and len(v) >= 3:
            out.append(f"    process {v[0]} {v[1]}: {(num(v[2]) or 0) / 1024:.1f} GiB")
        elif kind == "H" and len(v) >= 7:
            mt, ma, dt, da = (num(x) for x in v[3:7])
            ram = f"RAM {gib(mt - ma)}/{gib(mt)} GiB used" if mt and ma is not None else "RAM ?"
            disk = f"disk {gib(da)}/{gib(dt)} GiB free" if dt and da is not None else "disk ?"
            out.append(f"  host: load {v[0]} {v[1]} {v[2]}   {ram}   {disk}")
        elif kind == "J":
            out.append(f"  running job: {rest}")
    if not any(x.startswith("G,") for x in lines):
        out.append("  no NVIDIA GPU visible (nvidia-smi gave nothing)")
    return "\n".join(out)


def cmd_top(a):
    t = load_target()
    script = TOP.replace("DIR", q(t["dir"])) + (f"while :; do frame; sleep {a.watch}; done" if a.watch else "frame")
    proc = subprocess.Popen(ssh_base() + SSH_OPTS + [t["host"], script], stdout=subprocess.PIPE)
    frame, clear = [], a.watch and sys.stdout.isatty()
    try:
        for raw in proc.stdout:
            line = raw.decode(errors="replace").rstrip("\r\n")
            if line != "E":
                frame.append(line)
                continue
            if clear:
                print("\033[2J\033[H", end="")
            print(render_frame(frame, t["host"]), flush=True)
            if a.watch:
                print(f"  (every {a.watch}s; Ctrl+C stops watching, not any job)\n", flush=True)
            frame = []
    except KeyboardInterrupt:
        proc.terminate()
        return 0
    return proc.wait()


# ---------------------------------------------------------------- command line

def main(argv=None):
    p = argparse.ArgumentParser(prog="brownout gpu", description=__doc__.split("\n\n")[0])
    p.add_argument("--version", action="version", version=f"brownout gpu {VERSION}")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("doctor", help="check WSL, Colab CLI, key, ssh config, agent and target")
    s.add_argument("--key", default=DEFAULT_KEY)
    s = sub.add_parser("ssh-config", help="print the ~/.ssh/config block for a Colab runtime")
    s.add_argument("--host", default="colab-a100", help="ssh alias (default colab-a100)")
    s.add_argument("--session", default="brownout", help="Colab session name (default brownout)")
    s.add_argument("--key", default=DEFAULT_KEY, help=f"private key (default {DEFAULT_KEY})")
    s.add_argument("--colab", help="path of the colab command (default: found in WSL)")
    s = sub.add_parser("colab", help="read-only Colab CLI: " + ", ".join(COLAB_READONLY))
    s.add_argument("args", nargs=argparse.REMAINDER)
    sub.add_parser("version", help="adapter and Colab CLI versions")
    s = sub.add_parser("use", help="set the ssh host alias")
    s.add_argument("host")
    s.add_argument("--dir", default=DEFAULT_DIR, help=f"repo folder on the box (default {DEFAULT_DIR})")
    s.add_argument("--gpu", help="GPU name `check` expects, e.g. A100")
    s = sub.add_parser("check", help="GPU, Python, torch, disk, pushed commit and adapter")
    s.add_argument("--want", help="GPU name to expect (default: the one given to `use`)")
    s = sub.add_parser("push", help="send the code jobs need to the box")
    s.add_argument("--with", dest="with_paths", action="append", default=[], help="also send this path")
    s = sub.add_parser("setup", help="run tools/gpu_setup.sh on the box")
    s.add_argument("extras", nargs="*", help="e.g. verl")
    s.add_argument("--name")
    s = sub.add_parser("run", help="start a detached job, follow its log, summarize its telemetry")
    s.add_argument("--name", help="job name (default MMDD-HHMMSS)")
    s.add_argument("--env", action="append", default=[], help="KEY=VALUE for this job")
    s.add_argument("--sample", type=int, default=DEFAULT_SAMPLE, help="telemetry every N seconds (0 = off)")
    s.add_argument("--pull", help="when the job ends, pull this path (sha256-verified)")
    s.add_argument("--as", dest="pull_as", help="folder name under runs/gpu/ for --pull")
    s.add_argument("--no-follow", action="store_true")
    s.add_argument("command", nargs=argparse.REMAINDER)
    sub.add_parser("jobs", help="jobs on the box and their state")
    for name in ("logs", "kill"):
        s = sub.add_parser(name)
        s.add_argument("job")
        if name == "logs":
            s.add_argument("-f", "--follow", action="store_true")
            s.add_argument("-n", "--lines", type=int, default=50)
    s = sub.add_parser("pull", help="copy a file or folder from the box into runs/gpu/, sha256-verified")
    s.add_argument("path", help="relative to the repo folder on the box, or absolute")
    s.add_argument("--as", dest="name", help="folder name under runs/gpu/")
    sub.add_parser("shell", help="interactive shell in the repo folder")
    s = sub.add_parser("top", help="live GPU, process, host and job view")
    s.add_argument("--watch", type=int, default=0, metavar="SECONDS", help="refresh every N seconds")
    s = sub.add_parser("stats", help="a job's telemetry, summarized")
    s.add_argument("job")
    s.add_argument("--local", action="store_true", help="use the copy in logs/gpu/telemetry/, don't connect")
    s.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)      # keep our lines in order with ssh's
    try:
        return globals()["cmd_" + a.cmd.replace("-", "_")](a)
    except GpuError as e:
        print(f"  {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
