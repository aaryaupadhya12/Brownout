"""Name -> env. Anything that has an env's name can build it: the benchmark runner
(src/run.py), @QAHud re-grading saved runs, and later the Miles agent function.

To ship a new env, add a folder under src/envs/ (any depth, e.g. src/envs/CodingEnv/myenv/)
with an __init__.py that registers it:

    register(EnvSpec("brownout", BrownoutTasks, BrownoutEnv, BrownoutVerifierV1))

Nothing else changes: the registry finds every such folder on its own (_load_builtins).
Folders whose name starts with "_" (like src/envs/_template) are skipped.

The spec stores classes (factories), not instances: every episode needs a fresh env,
and with concurrency several episodes run at once.

A drop-in experiment folder needs no registration: get("./experiments/exp01_echo") loads it
(load_folder below), so `python -m src.run ./experiments/exp01_echo ...` works with no edit to src/.

Compare: verifiers imports a module by id (verifiers/v1/utils/loaders.py:163-199);
OpenEnv scans installed openenv-* packages (src/openenv/auto/_discovery.py).
"""

import hashlib
import importlib
import inspect
import json
import os
import sys
import threading
import types
from dataclasses import dataclass
from typing import Any, Callable

from .interface_v1 import Env, TaskSource, Verifier


ENVS_DIR = os.path.join(os.path.dirname(__file__), "envs")


@dataclass(frozen=True)
class EnvSpec:
    name: str
    tasks: Callable[[], TaskSource]     # e.g. BrownoutTasks
    env: Callable[[], Env]              # e.g. BrownoutEnv: called once per episode
    verifier: Callable[[], Verifier]    # e.g. BrownoutVerifierV1


@dataclass(frozen=True)
class FolderEnvSpec(EnvSpec):
    """An EnvSpec loaded from a folder: also keeps the folder, its config and its make_mcp."""
    folder: str = ""
    config: Any = None
    mcp_factory: Callable | None = None


REGISTRY: dict[str, EnvSpec] = {}
FOLDERS: dict[str, EnvSpec] = {}        # absolute folder path -> spec, loaded once
_loaded = False
_folder_lock = threading.Lock()


def register(spec: EnvSpec) -> None:
    if spec.name in REGISTRY:
        raise ValueError(f"Environment '{spec.name}' is already registered")
    REGISTRY[spec.name] = spec


def env_packages(root: str = ENVS_DIR) -> list[str]:
    """Module paths of every env folder under src/envs: a folder with an __init__.py.
    Folders inside an env (its own subpackages) and names starting with "_" are skipped."""
    found = []
    for folder, subdirs, files in os.walk(root):
        subdirs[:] = sorted(d for d in subdirs if not d.startswith(("_", ".")))
        if folder != root and "__init__.py" in files:
            rel = os.path.relpath(folder, os.path.dirname(root))
            found.append(".".join(rel.split(os.sep)))
            subdirs[:] = []      # an env's own subfolders are not separate envs
    return found


def _load_builtins() -> None:
    """Import every env package once, so their register() calls run."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    for module in env_packages():
        importlib.import_module(f"{__package__}.{module}")


def names() -> list[str]:
    """Every registered env name, sorted."""
    _load_builtins()
    return sorted(REGISTRY.keys())


def get(name: str) -> EnvSpec:
    """The spec for `name`: a registered env name, or the path of a drop-in experiment folder.
    A registered name always wins. Anything else raises KeyError listing the available names,
    e.g.  unknown env 'browout'; available: brownout"""
    _load_builtins()
    if name in REGISTRY:
        return REGISTRY[name]
    if os.path.isdir(name):
        return load_folder(name)
    raise KeyError(f"unknown env {name!r} (not a registered name, not a folder); available: {', '.join(names())}")


# ------------------------------------------------------------------ drop-in folders
# experiments/exp04_table_lookup/
#   config.json | config.yaml   optional settings: name, transport (inproc|http|stdio), system_prompt, ...
#   tasks.py      load(cfg) -> Tasks (or dicts with id/spec/seed); optional prompt(task) -> str
#   tools.py      make_mcp(task) -> BrownoutMCP; make_mcp(None) must work (it lists the tools)
#   verifier.py   one src.scoring.Verifier subclass (or VERIFIER = the class), reading (task, trace)
# or env.py with build_spec(cfg) -> EnvSpec, for a folder that wants full control.
# The folder is imported as a package of its own, so its files can import each other relatively
# (from .tools import ...) and two experiments' tasks.py never collide.

def read_config(folder: str) -> dict:
    """config.json, else config.yaml, else {}. Without PyYAML (not a Brownout dependency) a
    config.yaml may hold only flat `key: value` lines."""
    path = os.path.join(folder, "config.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    path = os.path.join(folder, "config.yaml")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        import yaml                                    # optional, if installed
        return yaml.safe_load(text) or {}
    except ImportError:
        return _flat_yaml(text, path)


def _flat_yaml(text: str, path: str) -> dict:
    out = {}
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split(" #")[0].rstrip() if not raw.lstrip().startswith("#") else ""
        if not line.strip():
            continue
        if raw[:1] in (" ", "\t", "-") or ":" not in line:
            raise ValueError(f"{path}:{n}: only flat `key: value` lines without PyYAML; use config.json")
        key, value = (part.strip() for part in line.split(":", 1))
        out[key] = _scalar(value)
    return out


def _scalar(v: str):
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    low = v.lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("null", "~", ""):
        return None
    for cast in (int, float):
        try:
            return cast(v)
        except ValueError:
            pass
    return v


def _folder_package(folder: str) -> str:
    """Import `folder` as a package with a name of its own; returns that name."""
    pkg = "_brownout_folder_" + hashlib.sha1(folder.encode("utf-8")).hexdigest()[:12]
    if pkg not in sys.modules:
        module = types.ModuleType(pkg)
        module.__path__ = [folder]
        module.__file__ = os.path.join(folder, "__init__.py")
        sys.modules[pkg] = module
    return pkg


def folder_module(spec: EnvSpec, name: str):
    """The module `name` (e.g. "fake") of a folder-loaded env, or None if the env is not a folder
    or the folder has no `name`.py."""
    folder = getattr(spec, "folder", "")
    if not folder or not os.path.exists(os.path.join(folder, f"{name}.py")):
        return None
    return importlib.import_module(f"{_folder_package(folder)}.{name}")


def _verifier_class(module):
    from .scoring import Verifier as ScoringVerifier
    if hasattr(module, "VERIFIER"):
        return module.VERIFIER
    found = [c for _, c in inspect.getmembers(module, inspect.isclass)
             if issubclass(c, ScoringVerifier) and c is not ScoringVerifier and c.__module__ == module.__name__]
    if len(found) != 1:
        raise ValueError(f"{module.__file__}: define exactly one Verifier subclass, or VERIFIER = <class> "
                         f"(found {[c.__name__ for c in found]})")
    return found[0]


def _as_task(item, index: int):
    from .interface_v1 import Task
    if isinstance(item, Task):
        return item
    if isinstance(item, dict) and "id" in item:
        return Task(str(item["id"]), int(item.get("seed", index)), item.get("spec", {}))
    raise TypeError(f"tasks.load must return Tasks or dicts with an 'id', got {type(item).__name__}")


def load_folder(path: str) -> EnvSpec:
    """The EnvSpec for a drop-in experiment folder (see the layout above). Loaded once per path."""
    folder = os.path.realpath(path)
    with _folder_lock:
        if folder in FOLDERS:
            return FOLDERS[folder]
        cfg = read_config(folder)
        pkg = _folder_package(folder)
        if os.path.exists(os.path.join(folder, "env.py")):
            spec = importlib.import_module(f"{pkg}.env").build_spec(cfg)
        else:
            spec = _spec_from_files(folder, pkg, cfg)
        FOLDERS[folder] = spec
        return spec


def _spec_from_files(folder: str, pkg: str, cfg: dict) -> FolderEnvSpec:
    from .mcp_env import DEFAULT_SYSTEM_PROMPT, McpEnv
    missing = [f for f in ("tasks.py", "tools.py", "verifier.py") if not os.path.exists(os.path.join(folder, f))]
    if missing:
        raise FileNotFoundError(f"{folder}: a drop-in env folder needs {', '.join(missing)} (or env.py)")
    tasks_mod = importlib.import_module(f"{pkg}.tasks")
    tools_mod = importlib.import_module(f"{pkg}.tools")
    verifier_cls = _verifier_class(importlib.import_module(f"{pkg}.verifier"))
    make_mcp = tools_mod.make_mcp

    class FolderTasks:
        def load(self):
            return [_as_task(t, i) for i, t in enumerate(tasks_mod.load(cfg))]

    transport = cfg.get("transport", "inproc")
    system_prompt = cfg.get("system_prompt") or getattr(tools_mod, "SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT)
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    command = [sys.executable, "-m", "src.mcp_core", "--folder", folder, "--task-id", "{task_id}"]

    def make_env():
        return McpEnv(make_mcp, transport=transport, system_prompt=system_prompt,
                      prompt_fn=getattr(tasks_mod, "prompt", None),
                      command=command if transport == "stdio" else None, cwd=repo,
                      terminal_tools=tuple(cfg.get("terminal_tools", ())),
                      timeout=float(cfg.get("timeout", 60)))

    return FolderEnvSpec(cfg.get("name") or os.path.basename(folder), FolderTasks, make_env, verifier_cls,
                         folder=folder, config=cfg, mcp_factory=make_mcp)
