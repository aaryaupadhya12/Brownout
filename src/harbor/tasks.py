"""Harbor task folders -> HarborTask. Read-only: a task folder is never changed here.

A Harbor task folder holds instruction.md, task.toml, environment/Dockerfile, tests/test.sh
(+ the files it runs) and optionally solution/solve.sh. See src/envs/HARBOR_GUIDE.md.

Identity is content, not a version string: tests_sha hashes every file under tests/ plus the
image reference, so a changed test file or a re-tagged image is a different task.
"""

import hashlib
import os
import re
import tomllib
from dataclasses import dataclass, field
from typing import Optional

NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]*/[a-z0-9][a-z0-9-]*")


@dataclass
class HarborTask:
    name: str
    path: str
    instruction: str
    image: str
    workdir: str
    tests: dict = field(repr=False)            # relative path under tests/ -> bytes
    solution: Optional[bytes] = field(default=None, repr=False)
    cpus: float = 1
    memory_gb: float = 2
    agent_timeout: float = 900
    verifier_timeout: float = 900
    tests_sha: str = ""

    @property
    def spec(self):
        """What the verifier may read: no paths, no test contents."""
        return {"name": self.name, "image": self.image, "workdir": self.workdir, "tests_sha": self.tests_sha,
                "verifier_timeout": self.verifier_timeout}


def _workdir(dockerfile):
    """The last WORKDIR in the Dockerfile (Docker's rule), resolving relative ones. '/' if none."""
    wd = "/"
    for line in dockerfile.splitlines():
        m = re.match(r"\s*WORKDIR\s+(\S+)", line, re.I)
        if m:
            nxt = m.group(1).strip("\"'")
            wd = nxt if nxt.startswith("/") else os.path.normpath(os.path.join(wd, nxt)).replace("\\", "/")
    return wd


def _read(path, mode="rb"):
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as f:
        return f.read()


def _read_tree(folder):
    out = {}
    for base, dirs, files in os.walk(folder):
        dirs.sort()
        for f in sorted(files):
            full = os.path.join(base, f)
            out[os.path.relpath(full, folder).replace("\\", "/")] = _read(full)
    return out


def tests_sha(tests, image):
    h = hashlib.sha256(image.encode())
    for rel in sorted(tests):
        h.update(b"\0" + rel.encode() + b"\0" + hashlib.sha256(tests[rel]).digest())
    return h.hexdigest()


def load_task(path):
    cfg = tomllib.loads(_read(os.path.join(path, "task.toml"), "r"))
    name = (cfg.get("task") or {}).get("name")
    if not name or not NAME_RE.fullmatch(name):
        raise ValueError(f"{path}: [task] name must be 'org/task', lowercase with hyphens (got {name!r})")
    env = cfg.get("environment") or {}
    image = env.get("docker_image")
    if not image:
        raise ValueError(f"{path}: needs [environment] docker_image (building a Dockerfile is not supported yet)")
    dockerfile = os.path.join(path, "environment", "Dockerfile")
    workdir = _workdir(_read(dockerfile, "r")) if os.path.exists(dockerfile) else "/"
    tests = _read_tree(os.path.join(path, "tests"))
    if "test.sh" not in tests:
        raise ValueError(f"{path}: tests/test.sh is missing")
    sol = os.path.join(path, "solution", "solve.sh")
    return HarborTask(
        name=name, path=path, instruction=_read(os.path.join(path, "instruction.md"), "r"),
        image=image, workdir=workdir, tests=tests,
        solution=_read(sol) if os.path.exists(sol) else None,
        cpus=float(env.get("cpus", 1)), memory_gb=round(float(env.get("memory_mb", 2048)) / 1024, 3),
        agent_timeout=float((cfg.get("agent") or {}).get("timeout_sec", 900)),
        verifier_timeout=float((cfg.get("verifier") or {}).get("timeout_sec", 900)),
        tests_sha=tests_sha(tests, image))


def load_tasks(root, names=None):
    """Every task folder under root (sorted), or only the named folders. Duplicate names are an error."""
    folders = sorted(d for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, "task.toml")))
    if names:
        missing = sorted(set(names) - set(folders))
        if missing:
            raise ValueError(f"no task folder for {missing} under {root}")
        folders = [d for d in folders if d in names]
    tasks, seen = [], set()
    for d in folders:
        t = load_task(os.path.join(root, d))
        if t.name in seen:
            raise ValueError(f"duplicate [task] name {t.name}")
        seen.add(t.name)
        tasks.append(t)
    return tasks
