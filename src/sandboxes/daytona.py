"""DaytonaBackend: Brownout's five sandbox operations on Daytona (app.daytona.io, SDK `v0` namespace).

Keys from app.daytona.io work with the SDK's v0 namespace (needs `daytona[v0-sdk]`); the v2
namespace is a different platform and answers `unauthorized` to them.

Rules (see the Daytona + Harbor proposal):
- DAYTONA_API_KEY comes from the host (Brownout/.env or the shell). It is never passed into a sandbox.
- Every sandbox carries labels (brownout_run, task, role) so `gc(run)` can delete what a crash left.
- Sandboxes are ephemeral and auto-stop when idle, so a dead process cannot leave one billing.
- Platform failures raise SandboxError; a non-zero exit code is returned, not raised.
Costs money when used: only tools/harbor_eval.py live commands and the opt-in live contract test call it.
"""

import base64
import os
import shlex
import time

from .base import ExecResult, SandboxError


def _wrap(cmd):
    """Run any multi-line bash script through exec, whatever shell the sandbox defaults to."""
    return "bash -c \"$(printf %s " + base64.b64encode(cmd.encode()).decode() + " | base64 -d)\""


class DaytonaBackend:
    name = "daytona"

    def __init__(self, region=None):
        from ..providers import load_env_file
        load_env_file()                     # Brownout/.env, git-ignored; a real env var wins
        if not os.environ.get("DAYTONA_API_KEY"):
            raise SandboxError("DAYTONA_API_KEY is not set: add DAYTONA_API_KEY=... to Brownout/.env")
        try:
            from daytona import Daytona
            from daytona.v0 import CreateSandboxFromImageParams, Resources
            self._client = Daytona().v0
        except ImportError as e:  # pragma: no cover - depends on the install
            raise SandboxError(f"needs `pip install \"daytona[v0-sdk]\"`: {e}")
        self._Params, self._Resources = CreateSandboxFromImageParams, Resources
        self.region = region

    def start(self, image, *, labels, cpus=1, memory_gb=2, env=None, lifetime_s=3600):
        params = self._Params(
            image=image, os_user="root", env_vars=dict(env or {}),
            labels={k: str(v)[:63] for k, v in labels.items()},
            resources=self._Resources(cpu=max(1, round(cpus)), memory=max(1, round(memory_gb))),
            auto_stop_interval=max(5, int(lifetime_s // 60)), ephemeral=True, target=self.region)
        deadline = time.time() + 1800
        while True:
            try:
                return self._client.create(params, timeout=1800)
            except Exception as e:
                # the account's total CPU/memory is full: wait for other sandboxes to finish, not an error
                if "limit exceeded" in str(e).lower() and time.time() < deadline:
                    time.sleep(20)
                    continue
                raise SandboxError(f"daytona: create failed for {image}: {type(e).__name__}: {e}")

    def exec(self, handle, cmd, *, cwd=None, env=None, timeout=None):
        try:
            r = handle.process.exec(_wrap(cmd), cwd=cwd, env=env, timeout=int(timeout) if timeout else None)
        except Exception as e:
            if "timeout" in type(e).__name__.lower():
                return ExecResult(None, "", str(e), timed_out=True)
            raise SandboxError(f"daytona: exec failed: {type(e).__name__}: {e}")
        return ExecResult(r.exit_code, r.result or "")

    def put(self, handle, data, remote_path):
        r = self.exec(handle, f"mkdir -p {shlex.quote(os.path.dirname(remote_path) or '/')}")
        if not r.ok:
            raise SandboxError(f"daytona: mkdir for {remote_path} failed: {r.stdout[-300:]}")
        try:
            handle.fs.upload_file(bytes(data), remote_path)
        except Exception as e:
            raise SandboxError(f"daytona: upload to {remote_path} failed: {e}")

    def get(self, handle, remote_path):
        try:
            return handle.fs.download_file(remote_path)
        except Exception as e:
            if "notfound" in type(e).__name__.lower() or "not found" in str(e).lower() or "404" in str(e):
                return None
            raise SandboxError(f"daytona: download of {remote_path} failed: {e}")

    def stop(self, handle):
        try:
            self._client.delete(handle, timeout=120)
        except Exception as e:
            if "notfound" not in type(e).__name__.lower():
                raise SandboxError(f"daytona: delete failed: {e}")

    def attach(self, sandbox_id):
        """A handle for a sandbox another process created (the MCP server uses this)."""
        try:
            return self._client.get(sandbox_id)
        except Exception as e:
            raise SandboxError(f"daytona: no sandbox {sandbox_id}: {e}")

    def gc(self, run_id):
        """Delete every sandbox labelled with this run. Returns how many were deleted."""
        n = 0
        for sb in list(self._client.list()):
            if (getattr(sb, "labels", None) or {}).get("brownout_run") == run_id:
                self.stop(sb)
                n += 1
        return n
