"""Sandboxes: where a container-backed task runs. One interface (base.py), several backends."""

from .base import Backend, ExecResult, SandboxError


def get_backend(name, **kw):
    if name == "fake":
        from .fake import FakeBackend
        return FakeBackend(**kw)
    if name == "daytona":
        from .daytona import DaytonaBackend
        return DaytonaBackend(**kw)
    raise ValueError(f"unknown sandbox backend '{name}': fake | daytona")


__all__ = ["Backend", "ExecResult", "SandboxError", "get_backend"]
