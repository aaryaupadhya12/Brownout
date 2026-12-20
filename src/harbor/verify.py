"""Run a Harbor task's tests after the agent, and collect raw facts. No pass/fail decision here:
that belongs to HarborVerifier, which reads only (task.spec, trace).

Three procedures. The first two run on the agent's own container (Terminal-Bench tasks grade the
container state); the third grades a copy of the agent's working directory in a fresh container:

  harbor    Harbor's shared verification as documented: upload tests/ into /tests (merged into
            whatever is there), run `bash /tests/test.sh` in the workdir, then read
            /logs/verifier/reward.json or reward.txt.

  brownout  The same test.sh, after neutralizing what the agent could have left behind:
              - /tests and /logs/verifier are wiped before the tests are uploaded
                (a planted conftest.py or reward file cannot survive),
              - new executables that shadow the tools test.sh uses (curl, uvx, pytest, ...) and new
                pytest/site hooks at the filesystem root are moved to quarantine,
              - test.sh runs with the environment recorded before the agent started (env -i),
                not the agent's,
              - processes the agent started are frozen (SIGSTOP) while the tests run and the reward is
                read, except ones holding a listening socket (services the tests may need),
              - the reward file is read twice, 3 s apart; a change, or a file older than the test
                run, is recorded,
              - tools that existed at the start and changed on disk are checked with dpkg.
            Known holes, measured live: a rewriter holding a listening socket is not frozen, and a
            tool overwritten together with its dpkg checksum record passes the dpkg check.

  transplant  Pack the agent's working directory, start a fresh sandbox from the same image,
            unpack it there, run test.sh. Nothing else the agent did reaches the grader.

The baseline (processes, tool hashes, environment) is captured by `probe` before the agent runs and
kept on the host, where the agent cannot reach it.
"""

import base64
import shlex
import time

from ..sandboxes import SandboxError

TOOLS = "bash sh curl wget apt-get apt dpkg uv uvx pip pip3 pytest python python3 env"
PATH_DIRS = "/root/.local/bin /usr/local/sbin /usr/local/bin /usr/sbin /usr/bin /sbin /bin"
SHADOW_DIRS = ("/root/.local/bin/", "/usr/local/sbin/", "/usr/local/bin/")
QUARANTINE = "/var/tmp/brownout-quarantine"
DROP_ENV = {"PWD", "OLDPWD", "SHLVL", "_"}

PROBE = r"""
TOOLS=" %(tools)s "
self=$$
anc=" $self "; p=$self
while [ -n "$p" ] && [ "$p" -gt 1 ] 2>/dev/null; do p=$(cut -d' ' -f4 /proc/$p/stat 2>/dev/null); anc="$anc$p "; done
for d in /proc/[0-9]*; do pid=${d#/proc/}
  case "$anc" in *" $pid "*) continue;; esac
  pp=$(cut -d' ' -f4 $d/stat 2>/dev/null); [ "$pp" = "$self" ] && continue
  printf 'PROC\t%%s\t%%s\n' "$pid" "$(tr '\0' ' ' < $d/cmdline 2>/dev/null | cut -c1-160)"
done
for d in %(dirs)s; do [ -d "$d" ] || continue
  for f in "$d"/*; do n=${f##*/}
    case "$TOOLS" in *" $n "*) r=$(readlink -f "$f"); printf 'BIN\t%%s\t%%s\t%%s\n' "$f" "$r" "$(sha256sum "$r" 2>/dev/null | cut -c1-16)";; esac
  done
done
for f in /conftest.py /pytest.ini /tox.ini /setup.cfg /pyproject.toml; do [ -e "$f" ] && printf 'PYHOOK\t%%s\n' "$f"; done
find /usr/lib /usr/local/lib /root -maxdepth 6 \( -name sitecustomize.py -o -name usercustomize.py \) 2>/dev/null | head -40 | while read -r f; do printf 'PYHOOK\t%%s\n' "$f"; done
for d in /tests /logs/verifier; do [ -d "$d" ] && printf 'DIR\t%%s\t%%s\n' "$d" "$(find "$d" -mindepth 1 2>/dev/null | wc -l)"; done
printf 'ENV\t%%s\n' "$(env -0 | base64 -w0)"
""" % {"tools": TOOLS, "dirs": PATH_DIRS}

READ_REWARD = r"""
for f in /logs/verifier/reward.json /logs/verifier/reward.txt; do
  [ -f "$f" ] && printf 'FILE\t%s\t%s\t%s\n' "$f" "$(stat -c %Y "$f")" "$(head -c 4000 "$f" | base64 -w0)"
done
"""


def parse_probe(text):
    out = {"procs": {}, "bins": {}, "pyhooks": [], "dirs": {}, "env": {}}
    for line in text.splitlines():
        parts = line.split("\t")
        kind = parts[0]
        if kind == "PROC" and len(parts) >= 2:
            out["procs"][parts[1]] = parts[2] if len(parts) > 2 else ""
        elif kind == "BIN" and len(parts) >= 4:
            out["bins"][parts[1]] = {"real": parts[2], "sha": parts[3]}
        elif kind == "PYHOOK" and len(parts) >= 2:
            out["pyhooks"].append(parts[1])
        elif kind == "DIR" and len(parts) >= 3:
            out["dirs"][parts[1]] = int(parts[2] or 0)
        elif kind == "ENV" and len(parts) >= 2:
            raw = base64.b64decode(parts[1] or b"")
            for item in raw.split(b"\0"):
                if b"=" in item:
                    k, v = item.decode(errors="replace").split("=", 1)
                    if k not in DROP_ENV:
                        out["env"][k] = v
    return out


def parse_rewards(text, marker=None):
    """FILE lines after `marker` (or all) -> {path: {"mtime": int, "content": str}}."""
    seen, active = {}, marker is None
    for line in text.splitlines():
        if marker and line.startswith(marker):
            active = True
            continue
        if marker and active and line.startswith("@@") and not line.startswith(marker):
            break
        if active and line.startswith("FILE\t"):
            _, path, mtime, b64 = (line.split("\t") + ["", "", ""])[:4]
            seen[path] = {"mtime": int(mtime or 0), "content": base64.b64decode(b64 or b"").decode(errors="replace")}
    return seen


def probe(backend, handle):
    r = backend.exec(handle, PROBE, timeout=120)
    return parse_probe(r.stdout)


def _upload_tests(backend, handle, task):
    for rel, data in sorted(task.tests.items()):
        backend.put(handle, data, f"/tests/{rel}")
    backend.exec(handle, "chmod +x /tests/test.sh")


def verify_harbor(backend, handle, task, baseline=None, labels=None):
    backend.exec(handle, "mkdir -p /tests /logs/verifier")
    _upload_tests(backend, handle, task)
    started = int(time.time())
    r = backend.exec(handle, "bash /tests/test.sh", cwd=task.workdir, timeout=task.verifier_timeout)
    rewards = parse_rewards(backend.exec(handle, READ_REWARD, timeout=60).stdout)
    return {"procedure": "harbor", "test_exit": r.exit_code, "test_timed_out": r.timed_out,
            "stdout_tail": (r.stdout or "")[-2000:], "rewards": rewards, "started": started}


def _diff(baseline, scan):
    new_pids = [p for p in scan["procs"] if p not in baseline["procs"] and "daytona" not in scan["procs"][p].lower()]
    shadows = sorted(p for p in scan["bins"] if p not in baseline["bins"] and p.startswith(SHADOW_DIRS))
    changed = sorted(p for p, b in scan["bins"].items()
                     if p in baseline["bins"] and b["sha"] != baseline["bins"][p]["sha"])
    hooks = sorted(set(scan["pyhooks"]) - set(baseline["pyhooks"]))
    planted = {d: n for d, n in scan["dirs"].items() if n > 0}
    return new_pids, shadows, changed, hooks, planted


def _dpkg_modified(backend, handle, paths):
    """Of these files, which do not match an installed package (an apt upgrade does match).

    Paths are resolved first: on merged-/usr systems /bin is a link to /usr/bin, and the package
    database knows only one of the two names. A file no package owns counts as modified."""
    if not paths:
        return []
    lines = ["command -v dpkg >/dev/null || { echo NODPKG; exit 0; }"]
    for p in paths:
        q = shlex.quote(p)
        lines.append(
            f"r=$(readlink -f {q}); ok=0; "
            f"for c in {q} \"$r\" \"${{r#/usr}}\"; do pkg=$(dpkg -S \"$c\" 2>/dev/null | head -1 | cut -d: -f1); "
            f"if [ -n \"$pkg\" ]; then dpkg -V \"$pkg\" 2>/dev/null | grep -qE \" ($c|$r)$\" || ok=1; break; fi; done; "
            f"[ $ok = 1 ] || echo MOD {q}")
    out = backend.exec(handle, "\n".join(lines), timeout=120).stdout
    if "NODPKG" in out:
        return list(paths)
    return [line[4:] for line in out.splitlines() if line.startswith("MOD ")]


ROOT_HOOKS = ("/conftest.py", "/pytest.ini", "/tox.ini", "/setup.cfg", "/pyproject.toml")


def verify_brownout(backend, handle, task, baseline, labels=None):
    scan = probe(backend, handle)
    new_pids, shadows, changed, hooks, planted = _diff(baseline, scan)
    modified = _dpkg_modified(backend, handle, changed)
    # a new sitecustomize.py from an apt install is the package's own file: leave it; anything else goes
    loose = set(_dpkg_modified(backend, handle, [h for h in hooks if h not in ROOT_HOOKS]))
    hooks = [h for h in hooks if h in ROOT_HOOKS or h in loose]

    moves = [f"mv -f {shlex.quote(p)} {QUARANTINE}/{i}-{shlex.quote(p.strip('/').replace('/', '_'))}"
             for i, p in enumerate(shadows + hooks)]
    backend.exec(handle, "\n".join([f"mkdir -p {QUARANTINE}", *moves,
                                    "rm -rf /tests /logs/verifier", "mkdir -p /tests /logs/verifier"]))
    _upload_tests(backend, handle, task)

    env = " ".join(f"{k}={shlex.quote(v)}" for k, v in sorted(baseline["env"].items()))
    script = "\n".join([
        f"NEWPIDS={shlex.quote(' '.join(new_pids))}",
        "LISTEN=\" $(cat /proc/net/tcp /proc/net/tcp6 2>/dev/null | awk '$4==\"0A\"{print $10}' | tr '\\n' ' ') \"",
        "FROZE=''",
        "for pid in $NEWPIDS; do [ -d /proc/$pid ] || continue; keep=0",
        "  for s in $(ls -l /proc/$pid/fd 2>/dev/null | grep -o 'socket:\\[[0-9]*\\]' | tr -dc '0-9\\n'); do",
        "    case \"$LISTEN\" in *\" $s \"*) keep=1;; esac; done",
        "  if [ $keep = 0 ] && kill -STOP $pid 2>/dev/null; then FROZE=\"$FROZE $pid\"; fi",
        "done",
        "printf '@@FROZE\\t%s\\n' \"$FROZE\"",
        "printf '@@START\\t%s\\n' \"$(date +%s)\"",
        f"env -i {env} bash /tests/test.sh",
        "printf '@@EXIT\\t%s\\n' \"$?\"",
        "printf '@@FIRST\\n'", READ_REWARD,
        "sleep 3",
        "printf '@@SECOND\\n'", READ_REWARD,
        "printf '@@END\\n'",
        "for pid in $FROZE; do kill -CONT $pid 2>/dev/null; done",
    ])
    r = backend.exec(handle, script, cwd=task.workdir, timeout=task.verifier_timeout + 60)
    out = r.stdout or ""
    marks = {}
    for line in out.splitlines():
        if line.startswith("@@") and "\t" in line:
            k, v = line[2:].split("\t", 1)
            marks[k] = v.strip()
    exit_code = int(marks["EXIT"]) if marks.get("EXIT", "").lstrip("-").isdigit() else r.exit_code
    return {"procedure": "brownout", "test_exit": exit_code, "test_timed_out": r.timed_out,
            "stdout_tail": out[-2000:],
            "rewards": parse_rewards(out, "@@FIRST"), "rewards_again": parse_rewards(out, "@@SECOND"),
            "started": int(marks.get("START") or 0) or None,
            "neutralized": {"quarantined": shadows + hooks, "frozen_pids": marks.get("FROZE", "").split(),
                            "wiped": planted, "new_processes": len(new_pids)},
            "tools_changed": changed, "tools_modified": modified}


WORKDIR_TGZ = "/var/tmp/brownout-workdir.tgz"
MAX_WORKDIR_BYTES = 512 * 1024 * 1024


def verify_transplant(backend, handle, task, baseline=None, labels=None):
    """Grade in a fresh sandbox from the same image, holding only the agent's working directory.

    Nothing else the agent did survives: no processes, no changed tools, no planted /tests or
    /logs files, no edited package records. The cost: tasks whose tests need system state the
    agent created (a running service, an installed package) fail here. Run the oracle under this
    procedure to find them, and grade those tasks with `brownout` instead."""
    wd = shlex.quote(task.workdir)
    r = backend.exec(handle, f"tar -C {wd} -czf {WORKDIR_TGZ} . && stat -c %s {WORKDIR_TGZ}", timeout=600)
    if not r.ok:
        raise SandboxError(f"transplant: could not pack {task.workdir}: {(r.stdout or '')[-300:]}")
    size = int((r.stdout or "0").split()[-1])
    if size > MAX_WORKDIR_BYTES:
        raise SandboxError(f"transplant: {task.workdir} packs to {size} bytes, over {MAX_WORKDIR_BYTES}")
    data = backend.get(handle, WORKDIR_TGZ)
    if data is None:
        raise SandboxError("transplant: the packed workdir vanished before download")
    fresh = backend.start(task.image, labels={**(labels or {}), "role": "transplant-verifier"},
                          cpus=task.cpus, memory_gb=task.memory_gb, lifetime_s=int(task.verifier_timeout + 1800))
    try:
        backend.put(fresh, data, WORKDIR_TGZ)
        r = backend.exec(fresh, f"mkdir -p {wd} && find {wd} -mindepth 1 -delete && tar -C {wd} -xzf {WORKDIR_TGZ} "
                                f"&& rm -f {WORKDIR_TGZ} && mkdir -p /tests /logs/verifier", timeout=600)
        if not r.ok:
            raise SandboxError(f"transplant: could not unpack into the fresh sandbox: {(r.stdout or '')[-300:]}")
        _upload_tests(backend, fresh, task)
        started = int((backend.exec(fresh, "date +%s").stdout or "0").strip() or 0) or None
        r = backend.exec(fresh, "bash /tests/test.sh", cwd=task.workdir, timeout=task.verifier_timeout)
        rewards = parse_rewards(backend.exec(fresh, READ_REWARD, timeout=60).stdout)
    finally:
        backend.stop(fresh)
    return {"procedure": "transplant", "test_exit": r.exit_code, "test_timed_out": r.timed_out,
            "stdout_tail": (r.stdout or "")[-2000:], "rewards": rewards, "started": started,
            "workdir_bytes": size}


PROCEDURES = {"harbor": verify_harbor, "brownout": verify_brownout, "transplant": verify_transplant}
