"""tools/gpu.py against a fake `ssh` that runs the remote command in a local bash, in a temp folder.

What these tests cannot show: a real Colab runtime (the proxy, its one-connection limit, whether a
detached job survives the ssh session ending there). Those need a rented GPU.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

from tools import gpu

GIT_BASH = "C:/Program Files/Git/bin/bash.exe"
BASH = GIT_BASH if os.path.exists(GIT_BASH) else shutil.which("bash")

FAKE_SSH = textwrap.dedent("""
    import os, subprocess, sys
    args = sys.argv[1:]
    while args and args[0].startswith("-"):
        args = args[2:] if args[0] == "-o" else args[1:]
    host, command = args[0], args[1]
    sys.exit(subprocess.call([os.environ["FAKE_BASH"], "-c",
                              'export PATH="$FAKE_BIN:$PATH"; ' + command]))
""")
NVIDIA_SMI = '#!/bin/sh\necho "NVIDIA A100-SXM4-40GB, 40960 MiB, 580.82.07"\n'


def posix(path):
    """C:\\x\\y -> /c/x/y, the path form Git Bash understands."""
    path = path.replace("\\", "/")
    return f"/{path[0].lower()}{path[2:]}" if path[1:2] == ":" else path


class FilesTest(unittest.TestCase):
    def test_secrets_and_ignored_folders_stay_home(self):
        with tempfile.TemporaryDirectory() as d:
            for f in ["a.py", "tools/x.sh", ".env", "prod.env", ".env.example", "id_ed25519", "k/key.pem",
                      "runs/r.json", "data/verl/t.parquet", ".git/HEAD", "src/__pycache__/a.pyc"]:
                os.makedirs(os.path.join(d, os.path.dirname(f)), exist_ok=True)
                open(os.path.join(d, f), "w").close()
            files, secret = gpu.repo_files(d)
            self.assertEqual(files, [".env.example", "a.py", "tools/x.sh"])
            self.assertEqual(sorted(secret), [".env", "id_ed25519", "k/key.pem", "prod.env"])
            files, _ = gpu.repo_files(d, extra=["data/verl"])
            self.assertIn("data/verl/t.parquet", files)
            with self.assertRaises(gpu.GpuError):
                gpu.repo_files(d, extra=["../elsewhere"])

    def test_targets_are_validated(self):
        with self.assertRaises(gpu.GpuError):
            gpu.check_target({"host": "-oProxyCommand=calc", "dir": "/content/brownout"})
        with self.assertRaises(gpu.GpuError):
            gpu.check_target({"host": "colab", "dir": "content/brownout"})
        gpu.check_target({"host": "root@colab-a100", "dir": "/content/brownout"})

    def test_command_words(self):
        self.assertEqual(gpu.as_command(["--", "python", "-m", "x", "a b"]), "python -m x 'a b'")
        self.assertEqual(gpu.as_command(["--", "nvidia-smi | head"]), "nvidia-smi | head")
        with self.assertRaises(gpu.GpuError):
            gpu.as_command(["--"])


@unittest.skipUnless(BASH, "needs bash")
class RoundTripTest(unittest.TestCase):
    """push -> check -> run -> jobs/logs -> pull, all through the fake ssh."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.local = os.path.join(self.tmp, "local")
        self.remote = os.path.join(self.tmp, "remote", "brownout")
        self.state = os.path.join(self.tmp, "state")
        fake_bin = os.path.join(self.tmp, "bin")
        os.makedirs(os.path.join(self.local, "tools"))
        os.makedirs(fake_bin)
        with open(os.path.join(self.local, "tools", "hello.py"), "w") as f:
            f.write("import os\nprint('hello from', os.environ.get('STAGE'))\n")
        with open(os.path.join(self.local, ".env"), "w") as f:
            f.write("SECRET=1\n")
        with open(os.path.join(fake_bin, "nvidia-smi"), "w", newline="\n") as f:
            f.write(NVIDIA_SMI)
        ssh_py = os.path.join(self.tmp, "fake_ssh.py")
        with open(ssh_py, "w") as f:
            f.write(FAKE_SSH)
        env = {"BROWNOUT_SSH": json.dumps([sys.executable, ssh_py]), "FAKE_BASH": BASH,
               "FAKE_BIN": posix(fake_bin), "BROWNOUT_GPU_STATE": self.state}
        self.patches = [mock.patch.dict(os.environ, env), mock.patch.object(gpu, "ROOT", self.local),
                        mock.patch.object(gpu, "commit", return_value=("abc1234", False))]
        for p in self.patches:
            p.start()
        self.assertEqual(gpu.main(["use", "fakehost", "--dir", posix(self.remote), "--gpu", "A100"]), 0)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wait_for(self, path, seconds=20):
        end = time.time() + seconds
        while not os.path.exists(path) and time.time() < end:
            time.sleep(0.2)
        return os.path.exists(path)

    def test_round_trip(self):
        self.assertEqual(gpu.main(["push"]), 0)
        self.assertTrue(os.path.exists(os.path.join(self.remote, "tools", "hello.py")))
        self.assertFalse(os.path.exists(os.path.join(self.remote, ".env")), ".env must never be sent")
        with open(os.path.join(self.remote, ".brownout_push.json")) as f:
            self.assertEqual(json.load(f)["sha"], "abc1234")

        self.assertEqual(gpu.main(["check"]), 0)                       # A100 seen, repo pushed
        self.assertEqual(gpu.main(["check", "--want", "H100"]), 3)     # wrong GPU is a problem

        py = posix(sys.executable)
        cmd = f"'{py}' tools/hello.py > out.txt && mkdir -p runs/r && cp out.txt runs/r/"
        self.assertEqual(gpu.main(["run", "--name", "j1", "--env", "STAGE=smoke", "--env", "HF_TOKEN=hf_x",
                                   "--no-follow", "--", cmd]), 0)
        self.assertTrue(self.wait_for(os.path.join(self.remote, ".gpu_jobs", "j1.exit")))
        with open(os.path.join(self.remote, ".gpu_jobs", "j1.exit")) as f:
            self.assertEqual(f.read().strip(), "0")
        with open(os.path.join(self.remote, "out.txt")) as f:
            self.assertIn("hello from smoke", f.read())
        with open(os.path.join(self.state, "jobs.jsonl")) as f:
            logged = json.loads(f.readline())
        self.assertEqual(logged["sha"], "abc1234")
        self.assertIn("HF_TOKEN=***", logged["env"])                    # secret values are not logged
        self.assertNotIn("hf_x", json.dumps(logged))

        self.assertEqual(gpu.main(["run", "--name", "j1", "--no-follow", "--", "true"]), 3)  # no reuse
        self.assertEqual(gpu.main(["run", "--name", "a;b", "--no-follow", "--", "true"]), 2)
        self.assertEqual(gpu.main(["jobs"]), 0)
        self.assertEqual(gpu.main(["logs", "j1"]), 0)

        self.assertEqual(gpu.main(["pull", "runs/r", "--as", "r1"]), 0)
        with open(os.path.join(self.local, "runs", "gpu", "r1", "out.txt")) as f:
            self.assertIn("hello from smoke", f.read())
        self.assertEqual(gpu.main(["pull", "runs/r", "--as", "r1"]), 2)   # never over an existing folder
        self.assertNotEqual(gpu.main(["pull", "runs/missing", "--as", "r2"]), 0)
        self.assertFalse(os.path.exists(os.path.join(self.local, "runs", "gpu", "r2")))


if __name__ == "__main__":
    unittest.main()
