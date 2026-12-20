"""FakeBackend: a dict filesystem and scripted exec results. Offline and free, like FakeModel.

Tests pass a responder(handle, cmd, cwd, env) -> ExecResult | None. None means "not scripted":
the fake then answers a few commands itself (mkdir, cat, rm) against its dict filesystem, and
exit 0 with no output for anything else.
"""

import itertools
import shlex

from .base import ExecResult, SandboxError

_ids = itertools.count(1)


class FakeBackend:
    name = "fake"

    def __init__(self, responder=None, fail_start=False):
        self.responder = responder
        self.fail_start = fail_start
        self.live = {}          # id -> handle, for leak checks
        self.calls = []         # (id, cmd)

    def start(self, image, *, labels, cpus=1, memory_gb=2, env=None, lifetime_s=3600):
        if self.fail_start:
            raise SandboxError("fake: create failed")
        h = {"id": f"fake-{next(_ids)}", "image": image, "labels": dict(labels), "fs": {}, "env": dict(env or {})}
        self.live[h["id"]] = h
        return h

    def exec(self, handle, cmd, *, cwd=None, env=None, timeout=None):
        self._check(handle)
        self.calls.append((handle["id"], cmd))
        if self.responder:
            r = self.responder(handle, cmd, cwd, env)
            if r is not None:
                return r
        words = shlex.split(cmd) if cmd.strip() else []
        if words[:1] == ["cat"] and len(words) == 2:
            data = handle["fs"].get(words[1])
            return ExecResult(0, data.decode()) if data is not None else ExecResult(1, "", "No such file")
        if words[:2] == ["rm", "-f"]:
            for p in words[2:]:
                handle["fs"].pop(p, None)
        return ExecResult(0)

    def put(self, handle, data, remote_path):
        self._check(handle)
        handle["fs"][remote_path] = bytes(data)

    def get(self, handle, remote_path):
        self._check(handle)
        return handle["fs"].get(remote_path)

    def stop(self, handle):
        self.live.pop(handle["id"], None)

    def _check(self, handle):
        if handle["id"] not in self.live:
            raise SandboxError(f"fake: sandbox {handle['id']} is not running")
