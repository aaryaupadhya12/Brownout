"""tools/gpu.py against a fake `ssh` that runs the remote command in a local bash, in a temp folder.

What these tests cannot show: a real Colab runtime (the proxy, its one-connection limit, whether a
detached job survives the ssh session ending there). Those need a rented GPU.
"""

import contextlib
import io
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
NVIDIA_SMI = textwrap.dedent("""\
    #!/bin/sh
    case "$*" in
      *query-compute-apps*) echo "4242, python3, 2048" ;;
      *query-gpu=timestamp*)
        n=1; case "$*" in *" -l "*) n=3 ;; esac
        i=0; while [ $i -lt $n ]; do
          echo "2026/12/21 10:00:0$i.000, 0, NVIDIA A100-SXM4-40GB, 9$i, 40, 20000, 40960, 61, 250.5, 400.00, 1410, 1410, P0, 0x0000000000000004"
          i=$((i+1)); sleep 0.2
        done ;;
      *query-gpu=index*) echo "0, NVIDIA A100-SXM4-40GB, 93, 20000, 40960, 61, 250.5, 400.00, P0" ;;
      *) echo "NVIDIA A100-SXM4-40GB, 40960 MiB, 580.82.07" ;;
    esac
""")


def posix(path):
    """C:\\x\\y -> /c/x/y, the path form Git Bash understands."""
    path = path.replace("\\", "/")
    return f"/{path[0].lower()}{path[2:]}" if path[1:2] == ":" else path


class FilesTest(unittest.TestCase):
    def test_secrets_and_ignored_folders_stay_home(self):       # and only job code goes (1.1.0)
        with tempfile.TemporaryDirectory() as d:
            for f in ["a.py", "README.md", "Docs/plan.md", "research/idea.py", "site/index.html", "RESEARCH_BIBLE.md",
                      "requirements.txt", "LICENSE", "src/m.py", "tools/x.sh", "configs/c.json", ".env",
                      "src/.env", "configs/prod.env", "tools/id_ed25519", "configs/k/key.pem",
                      "runs/r.json", "data/verl/t.parquet", ".git/HEAD", "src/__pycache__/a.pyc"]:
                os.makedirs(os.path.join(d, os.path.dirname(f)), exist_ok=True)
                open(os.path.join(d, f), "w").close()
            files, secret = gpu.repo_files(d)
            self.assertEqual(files, ["LICENSE", "configs/c.json", "requirements.txt", "src/m.py", "tools/x.sh"])
            self.assertEqual(sorted(secret), ["configs/k/key.pem", "configs/prod.env", "src/.env", "tools/id_ed25519"])
            files, _ = gpu.repo_files(d, extra=["data/verl", "Docs/plan.md"])
            self.assertIn("data/verl/t.parquet", files)
            self.assertIn("Docs/plan.md", files)                          # --with is the explicit way to send more
            with self.assertRaises(gpu.GpuError):
                gpu.repo_files(d, extra=["../elsewhere"])

    def test_targets_are_validated(self):
        with self.assertRaises(gpu.GpuError):
            gpu.check_target({"host": "-oProxyCommand=calc", "dir": "/content/brownout"})
        with self.assertRaises(gpu.GpuError):
            gpu.check_target({"host": "colab", "dir": "content/brownout"})
        gpu.check_target({"host": "root@colab-a100", "dir": "/content/brownout"})

    def test_ssh_config_goes_through_wsl_without_rm(self):
        text = gpu.ssh_config_text("colab-a100", "brownout", "C:\\Users\\me\\.ssh\\colab_brownout",
                                   "/home/me/.local/bin/colab", windows=True)
        self.assertIn("Host colab-a100", text)
        self.assertIn("wsl.exe -d Ubuntu --exec /home/me/.local/bin/colab ssh --proxy-mode -s brownout "
                      "-i /mnt/c/Users/me/.ssh/colab_brownout.pub", text)
        self.assertIn("IdentitiesOnly yes", text)
        self.assertNotIn("--rm", text.split("ProxyCommand", 1)[1].splitlines()[0])
        with self.assertRaises(gpu.GpuError):
            gpu.ssh_config_text("colab-a100", "a;b", "k", "colab")
        with self.assertRaises(gpu.GpuError):
            gpu.ssh_config_text("-oProxyCommand=calc", "brownout", "k", "colab")

    def test_keys_must_be_ed25519_or_ecdsa(self):
        with tempfile.TemporaryDirectory() as d:
            key = os.path.join(d, "k")
            self.assertIn("ssh-keygen", gpu.key_problem(key))
            open(key, "w").close()
            with open(key + ".pub", "w") as f:
                f.write("ssh-rsa AAAA me")
            self.assertIn("only ed25519 or ecdsa", gpu.key_problem(key))
            with open(key + ".pub", "w") as f:
                f.write("ssh-ed25519 AAAA me")
            self.assertIsNone(gpu.key_problem(key))

    def test_colab_passthrough_is_read_only(self):
        with self.assertRaises(gpu.GpuError):
            gpu.cmd_colab(mock.Mock(args=["new", "-s", "x", "--gpu", "A100"]))
        with self.assertRaises(gpu.GpuError):
            gpu.cmd_colab(mock.Mock(args=[]))
        argv = gpu.colab_argv(["usage"])
        self.assertEqual(argv[-2:], ["colab", "usage"] if os.name == "nt" else ["colab", "usage"][-2:])

    def test_manifest_and_pull_verification(self):
        h = "a" * 64
        self.assertEqual(gpu.parse_manifest(f"{h}  ./x/y.json\n{h} *z.txt\nnoise"), {"x/y.json": h, "z.txt": h})
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "f.txt"), "w") as f:
                f.write("data")
            good = gpu.sha256_file(os.path.join(d, "f.txt"))
            self.assertEqual(gpu.verify_pull(d, {"f.txt": good}), (["f.txt"], [], []))
            self.assertEqual(gpu.verify_pull(d, {"f.txt": h, "gone.txt": h}), ([], ["gone.txt"], ["f.txt"]))

    def test_summary_warns_in_plain_words(self):
        head = "# brownout-gpu 1.1.0 every=5 fields=" + ",".join(gpu.GPU_FIELDS + [gpu.REASON_FIELDS[0]])
        rows = [f"2026/12/21 10:00:{10 * i:02d}.000, 0, NVIDIA A100, {u}, 1, {m}, 40960, {t}, 300, 400, 1410, 1410, P0, 0x{r}"
                for i, (u, m, t, r) in enumerate([(0, 39500, 70, "1"), (5, 39800, 87, "40"), (95, 39900, 80, "4")])]
        host = "# brownout-gpu 1.1.0 every=5 fields=" + ",".join(gpu.HOST_FIELDS) + "\n1,2.0,800000,8000000,4000000"
        s = gpu.summarize(head + "\n" + "\n".join(rows), host)
        g = s["gpus"][0]
        self.assertEqual((g["util_max"], g["mem_peak_mib"], g["temp_max"]), (95.0, 39900.0, 87.0))
        self.assertEqual(s["seconds"], 25)
        text = " | ".join(s["warnings"])
        for expected in ("under 10% busy", "close to out-of-memory", "87 C", "hardware thermal",
                         "software power cap", "RAM peaked at 90%", "3.8 GiB free"):
            self.assertIn(expected, text)
        self.assertIn("no telemetry", gpu.summarize("", "")["warnings"][0])

    def test_top_frame_reads_plainly(self):
        text = gpu.render_frame(["T,2026-12-21 10:00:00", "G,0, NVIDIA A100, 93, 20480, 40960, 61, 250.5, 400.00, P0",
                                 "P,4242, python3, 2048", "H,1.0,0.5,0.2,8388608,4194304,104857600,52428800",
                                 "J,train-smoke"], "colab-a100")
        for expected in ("busy 93%", "memory 20.0/40.0 GiB (50%)", "process 4242 python3: 2.0 GiB",
                         "RAM 4.0/8.0 GiB used", "disk 50.0/100.0 GiB free", "running job: train-smoke"):
            self.assertIn(expected, text)
        self.assertIn("no NVIDIA GPU visible", gpu.render_frame(["T,now"]))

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
        os.makedirs(os.path.join(self.local, "Docs"))
        with open(os.path.join(self.local, "Docs", "plan.md"), "w") as f:
            f.write("unpublished\n")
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
        self.assertFalse(os.path.exists(os.path.join(self.remote, "Docs")), "docs stay home (closed source)")
        with open(os.path.join(self.remote, ".brownout_push.json")) as f:
            stamp = json.load(f)
        self.assertEqual((stamp["sha"], stamp["adapter"]), ("abc1234", gpu.VERSION))

        self.assertEqual(gpu.main(["check"]), 0)                       # A100 seen, repo pushed
        self.assertEqual(gpu.main(["check", "--want", "H100"]), 3)     # wrong GPU is a problem

        py = posix(sys.executable)
        cmd = f"'{py}' tools/hello.py > out.txt && mkdir -p runs/r && cp out.txt runs/r/ && sleep 1.5"
        self.assertEqual(gpu.main(["run", "--name", "j1", "--env", "STAGE=smoke", "--env", "HF_TOKEN=hf_x",
                                   "--sample", "1", "--no-follow", "--", cmd]), 0)
        self.assertTrue(self.wait_for(os.path.join(self.remote, ".gpu_jobs", "j1.exit")))
        with open(os.path.join(self.remote, ".gpu_jobs", "j1.exit")) as f:
            self.assertEqual(f.read().strip(), "0")
        with open(os.path.join(self.remote, "out.txt")) as f:
            self.assertIn("hello from smoke", f.read())
        with open(os.path.join(self.state, "jobs.jsonl")) as f:
            logged = json.loads(f.readline())
        self.assertEqual((logged["sha"], logged["adapter"], logged["telemetry_every"]), ("abc1234", gpu.VERSION, 1))
        self.assertIn("HF_TOKEN=***", logged["env"])                    # secret values are not logged
        self.assertNotIn("hf_x", json.dumps(logged))

        self.assertEqual(gpu.main(["run", "--name", "j1", "--no-follow", "--", "true"]), 3)  # no reuse
        self.assertEqual(gpu.main(["run", "--name", "a;b", "--no-follow", "--", "true"]), 2)
        self.assertEqual(gpu.main(["jobs"]), 0)
        self.assertEqual(gpu.main(["logs", "j1"]), 0)

        out = io.StringIO()                                              # telemetry: sampled, copied home, summarized
        with contextlib.redirect_stdout(out):
            self.assertEqual(gpu.main(["stats", "j1"]), 0)
        self.assertIn("NVIDIA A100-SXM4-40GB: busy", out.getvalue())
        self.assertIn("software power cap", out.getvalue())
        with open(os.path.join(self.state, "telemetry", "j1.gpu.csv")) as f:
            self.assertTrue(f.readline().startswith(f"# brownout-gpu {gpu.VERSION} every=1 fields=timestamp"))
        self.assertTrue(os.path.exists(os.path.join(self.state, "telemetry", "j1.host.csv")))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(gpu.main(["stats", "j1", "--local", "--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["gpus"][0]["util_max"], 92.0)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(gpu.main(["top"]), 0)
        self.assertIn("busy 93%", out.getvalue())
        self.assertIn("process 4242 python3", out.getvalue())
        self.assertEqual(gpu.main(["run", "--name", "j0", "--sample", "0", "--no-follow", "--", "true"]), 0)

        self.assertEqual(gpu.main(["pull", "runs/r", "--as", "r1"]), 0)
        with open(os.path.join(self.state, "pulls.jsonl")) as f:
            pulled = json.loads(f.readline())
        self.assertEqual((pulled["verified"], pulled["changed"], pulled["missing"]), (1, [], []))
        with open(os.path.join(self.local, "runs", "gpu", "r1", "out.txt")) as f:
            self.assertIn("hello from smoke", f.read())
        self.assertEqual(gpu.main(["pull", "runs/r", "--as", "r1"]), 2)   # never over an existing folder
        self.assertNotEqual(gpu.main(["pull", "runs/missing", "--as", "r2"]), 0)
        self.assertFalse(os.path.exists(os.path.join(self.local, "runs", "gpu", "r2")))


if __name__ == "__main__":
    unittest.main()
