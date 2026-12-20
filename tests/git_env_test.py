"""Tests that build throwaway git repos must never touch the real one, even when run from a git hook.

On 2026-12-19 a pre-push hook exported GIT_DIR (git does this for every hook, see `git help githooks`), preflight
passed it on to the test suite, and the tests' `git init` / `git commit` / `git switch -c` went into the real
repository: core.bare=true, two fake branches, and a test commit on the branch being pushed. Fixed in
preflight.child_env, prod_bible's test runner, and the three tests that build repos.
    python -m unittest tests.git_env_test
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tools import preflight

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def git(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-c", "user.name=v", "-c", "user.email=v@v", *args], env=env, check=True,
                          capture_output=True, text=True).stdout.strip()


class TestGitEnv(unittest.TestCase):
    def test_child_env_drops_git_variables(self):
        with mock.patch.dict(os.environ, {"GIT_DIR": "x", "GIT_WORK_TREE": "y", "GIT_INDEX_FILE": "z"}):
            env = preflight.child_env()
        self.assertEqual([k for k in env if k.startswith("GIT_")], [])

    def test_repo_building_tests_leave_the_hooks_repo_alone(self):
        # The real case: GIT_DIR names a worktree's git folder, as it does when you push from a worktree.
        d = tempfile.mkdtemp(prefix="git-env-victim-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        repo, wt = os.path.join(d, "repo"), os.path.join(d, "wt")
        git("init", "-q", repo)
        git("-C", repo, "commit", "-q", "--allow-empty", "-m", "victim")
        git("-C", repo, "worktree", "add", "-q", wt, "-b", "side")
        before = git("-C", repo, "for-each-ref", "--format=%(refname) %(objectname)")
        env = dict(os.environ, GIT_DIR=os.path.join(repo, ".git", "worktrees", "wt"))
        test = "tests.cicd_gate_test.GateTest.test_antigravity_overlap_must_be_named"
        r = subprocess.run([sys.executable, "-m", "unittest", test], cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertEqual(git("-C", repo, "for-each-ref", "--format=%(refname) %(objectname)"), before)
        self.assertEqual(git("-C", repo, "config", "core.bare"), "false")
        self.assertEqual(git("-C", wt, "symbolic-ref", "--short", "HEAD"), "side")


STUB = """#!/bin/sh
echo "$*" >> "$STUB_LOG"
case "$*" in *preflight.py*) cat >/dev/null; exit "$STUB_PREFLIGHT_EXIT";; esac
exit 0
"""


@unittest.skipUnless(shutil.which("sh"), "needs sh (Git Bash) to run the hook")
class TestPrePushHook(unittest.TestCase):
    """The hook runs prod bible, gate, then preflight once, and exits with preflight's status. Until 2026-12-19 it
    piped into `exec`, which in a pipeline only replaced a subshell: the loop ran preflight again with the next
    Python on the list, then always exited 1 ("no Python 3.10+ found")."""

    def run_hook(self, preflight_exit):
        d = tempfile.mkdtemp(prefix="pre-push-hook-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        git("init", "-q", d)
        hook, stub, log = os.path.join(d, "pre-push"), os.path.join(d, "fakepy"), os.path.join(d, "calls.log")
        shutil.copy(os.path.join(ROOT, ".githooks", "pre-push"), hook)
        with open(stub, "w", newline="\n") as f:
            f.write(STUB)
        os.chmod(stub, 0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(PREFLIGHT_PYTHON=stub.replace("\\", "/"), STUB_LOG=log, STUB_PREFLIGHT_EXIT=str(preflight_exit))
        r = subprocess.run(["sh", hook, "origin", "https://example.invalid/x"], cwd=d, env=env, capture_output=True,
                           text=True, input="refs/heads/a 1 refs/heads/a 0\n", timeout=60)
        with open(log) as f:
            calls = f.read().splitlines()
        return r, calls

    def test_exits_with_preflights_status_after_one_run(self):
        for code in (0, 3):
            r, calls = self.run_hook(code)
            self.assertEqual(r.returncode, code, r.stderr)
            self.assertEqual(sum("preflight.py" in c for c in calls), 1, calls)
            self.assertNotIn("no Python", r.stderr)


if __name__ == "__main__":
    unittest.main()
