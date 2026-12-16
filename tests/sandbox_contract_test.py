"""The sandbox contract: the same script gives the same result on every backend.

FakeBackend always runs (offline, free). Daytona runs only with BROWNOUT_LIVE_DAYTONA=1 and
DAYTONA_API_KEY set: it creates one small sandbox and costs a few cents.
"""

import os
import unittest

from src.sandboxes import SandboxError, get_backend


def contract(case, backend, image):
    h = backend.start(image, labels={"brownout_run": "contract-test", "task": "contract", "role": "test"},
                      cpus=1, memory_gb=1, lifetime_s=900)
    try:
        backend.put(h, b"hello brownout\n", "/tmp/bo/hello.txt")
        case.assertEqual(backend.get(h, "/tmp/bo/hello.txt"), b"hello brownout\n")
        case.assertIsNone(backend.get(h, "/tmp/bo/missing.txt"))
        r = backend.exec(h, "cat /tmp/bo/hello.txt")
        case.assertTrue(r.ok)
        case.assertIn("hello brownout", r.stdout)
        r = backend.exec(h, "exit 3")
        case.assertEqual(r.exit_code, 3)        # a non-zero exit is data, not an exception
        case.assertFalse(r.ok)
    finally:
        backend.stop(h)


def fake_responder(handle, cmd, cwd, env):
    from src.sandboxes import ExecResult
    if cmd == "exit 3":
        return ExecResult(3)
    return None


class FakeContract(unittest.TestCase):
    def test_contract(self):
        b = get_backend("fake", responder=fake_responder)
        contract(self, b, "ubuntu:24.04")
        self.assertEqual(b.live, {}, "a sandbox was left running")

    def test_stopped_sandbox_refuses_calls(self):
        b = get_backend("fake")
        h = b.start("x", labels={})
        b.stop(h)
        with self.assertRaises(SandboxError):
            b.exec(h, "true")

    def test_failed_create_is_sandbox_error(self):
        with self.assertRaises(SandboxError):
            get_backend("fake", fail_start=True).start("x", labels={})

    def test_unknown_backend(self):
        with self.assertRaises(ValueError):
            get_backend("nope")


@unittest.skipUnless(os.environ.get("BROWNOUT_LIVE_DAYTONA") == "1" and os.environ.get("DAYTONA_API_KEY"),
                     "live Daytona test: set BROWNOUT_LIVE_DAYTONA=1 and DAYTONA_API_KEY (costs a few cents)")
class DaytonaContract(unittest.TestCase):
    def test_contract(self):
        contract(self, get_backend("daytona"), "ubuntu:24.04")


if __name__ == "__main__":
    unittest.main()
