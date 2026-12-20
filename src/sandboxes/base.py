"""The sandbox interface: five operations every backend provides.

A handle is whatever the backend needs to find its sandbox again (a Daytona sandbox object,
a dict for the fake). Nothing above this file knows which backend is running.

Failure rules (CLAUDE.md: keep infra errors separate from model failures):
- exec never raises on a non-zero exit: the exit code is data.
- A sandbox that cannot be created, or a call the platform cannot complete, raises SandboxError.
  Callers turn that into grader.ok=False, never reward 0.
"""

from dataclasses import dataclass
from typing import Optional, Protocol


@dataclass
class ExecResult:
    exit_code: Optional[int]       # None: the platform did not report one (infra problem)
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


class SandboxError(RuntimeError):
    """The sandbox platform failed (create, exec transport, file transfer). Not a model failure."""


class Backend(Protocol):
    name: str

    def start(self, image: str, *, labels: dict, cpus: float = 1, memory_gb: float = 2,
              env: Optional[dict] = None, lifetime_s: int = 3600): ...

    def exec(self, handle, cmd: str, *, cwd: Optional[str] = None, env: Optional[dict] = None,
             timeout: Optional[float] = None) -> ExecResult: ...

    def put(self, handle, data: bytes, remote_path: str) -> None: ...

    def get(self, handle, remote_path: str) -> Optional[bytes]: ...

    def stop(self, handle) -> None: ...
