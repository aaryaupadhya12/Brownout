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


if __name__ == "__main__":
    unittest.main()
