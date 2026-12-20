"""tools/prod_bible.py on a throwaway git repo, plus a guard that the real registry matches the real code.

Not shown here: that Claude Code actually runs the PreToolUse hook (that needs a live session).
"""

import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout

from tools import prod_bible as pb

# These tests build throwaway git repos. Under a git hook GIT_DIR and GIT_WORK_TREE are set, and every git call here
# would then hit the real repository (it did, on 2026-12-19), so drop them before anything runs.
for _name in [k for k in os.environ if k.startswith("GIT_")]:
    del os.environ[_name]

CASE = {"id": "adder", "title": "adds", "status": "live", "version": "1.0.0",
        "entry": ["lib.py::add", "lib.py::Box.size", "run.sh~python lib.py"], "tests": ["test_lib.py"],
        "run": "python -m unittest test_lib", "changelog": [{"version": "1.0.0", "date": "2026-12-16", "note": "first"}]}
LIB = "def add(a, b):\n    return a + b\n\n\nclass Box:\n    def size(self):\n        return 1\n"


def git(d, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null", *args],
                   cwd=d, check=True, capture_output=True)


def write(d, path, text):
    os.makedirs(os.path.dirname(os.path.join(d, path)) or d, exist_ok=True)
    with open(os.path.join(d, path), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def registry(d, *cases):
    write(d, pb.REGISTRY, json.dumps({"cases": list(cases)}, indent=1))


@unittest.skipUnless(shutil.which("git"), "needs git")
class ProdBibleTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        git(self.d, "init", "-q")
        write(self.d, "lib.py", LIB)
        write(self.d, "run.sh", "python lib.py\n")
        write(self.d, "test_lib.py", "import unittest\n")
        registry(self.d, CASE)
        git(self.d, "add", "-A")
        git(self.d, "commit", "-qm", "first")
        self.repo = pb.Repo(self.d)

    def tearDown(self):
        self.repo.close()
        shutil.rmtree(self.d, ignore_errors=True)

    def check(self, **kw):
        code, lines = pb.run_check(self.repo, **kw)
        return code, "\n".join(lines)

    def test_clean_tree_passes(self):
        code, out = self.check()
        self.assertEqual(code, 0, out)
        self.assertIn("adder", out)

    def test_removed_function_or_text_fails(self):
        write(self.d, "lib.py", "class Box:\n    pass\n")
        write(self.d, "run.sh", "echo nothing\n")
        code, out = self.check()
        self.assertEqual(code, 2)
        self.assertIn("lib.py no longer defines add", out)
        self.assertIn("lib.py no longer defines Box.size", out)
        self.assertIn("run.sh no longer contains", out)

    def test_deleting_a_case_from_the_registry_fails(self):
        registry(self.d)
        code, out = self.check()
        self.assertEqual(code, 2)
        self.assertIn("deleted from the registry", out)

    def test_retiring_needs_a_reason_and_keeps_history(self):
        registry(self.d, {**CASE, "status": "retired"})
        self.assertEqual(self.check()[0], 2)
        registry(self.d, {**CASE, "status": "retired", "retired_reason": "replaced by adder2"})
        write(self.d, "lib.py", "")                       # a retired case's code may go
        code, out = self.check()
        self.assertEqual(code, 0, out)

    def test_dropping_an_entry_needs_a_version_bump(self):
        registry(self.d, {**CASE, "entry": ["lib.py::add"]})
        code, out = self.check()
        self.assertEqual(code, 2)
        self.assertIn("without a version bump", out)
        log = CASE["changelog"] + [{"version": "2.0.0", "date": "2026-12-17", "note": "Box moved out"}]
        registry(self.d, {**CASE, "entry": ["lib.py::add"], "version": "2.0.0", "changelog": log})
        self.assertEqual(self.check()[0], 0)

    def test_version_must_match_changelog_and_never_go_down(self):
        registry(self.d, {**CASE, "version": "1.1.0"})
        self.assertIn("last changelog entry", self.check()[1])
        registry(self.d, {**CASE, "version": "0.9.0", "changelog": [{"version": "0.9.0"}]})
        self.assertIn("version went down", self.check()[1])

    def test_changed_code_without_bump_warns_only(self):
        write(self.d, "lib.py", LIB + "\n# tweak\n")
        code, out = self.check()
        self.assertEqual(code, 0)
        self.assertIn("WARN: adder: lib.py changed", out)

    def test_commit_mode_compares_with_parent(self):
        registry(self.d)
        git(self.d, "commit", "-qam", "drop the case")
        code, out = self.check(head="HEAD", base="HEAD~1")
        self.assertEqual(code, 2)
        self.assertIn("deleted from the registry", out)

    def test_claude_hook(self):
        path = os.path.join(self.d, "lib.py")
        out = pb.claude_hook({"tool_name": "Edit", "tool_input": {"file_path": path, "old_string": "return a + b",
                                                                  "new_string": "return b + a"}}, self.repo)
        hso = out["hookSpecificOutput"]
        self.assertIn("adder", hso["additionalContext"])
        self.assertNotIn("permissionDecision", hso)        # a safe edit is not interrupted
        out = pb.claude_hook({"tool_name": "Write", "tool_input": {"file_path": path, "content": "x = 1\n"}}, self.repo)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assertIn("lib.py::add", out["hookSpecificOutput"]["permissionDecisionReason"])
        out = pb.claude_hook({"tool_name": "MultiEdit", "tool_input": {"file_path": path, "edits": [
            {"old_string": "class Box:\n    def size(self):\n        return 1\n", "new_string": ""}]}}, self.repo)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assertIsNone(pb.claude_hook({"tool_name": "Write", "tool_input": {
            "file_path": os.path.join(self.d, "other.py"), "content": ""}}, self.repo))
        self.assertIsNone(pb.claude_hook({"tool_name": "Write", "tool_input": {
            "file_path": os.path.join(tempfile.gettempdir(), "x.py"), "content": ""}}, self.repo))

    def test_dashboard_shows_history_including_deleted_cases(self):
        registry(self.d, CASE, {**CASE, "id": "adder2"})
        git(self.d, "commit", "-qam", "second case")
        registry(self.d, CASE)
        git(self.d, "commit", "-qam", "lose it")
        with redirect_stdout(io.StringIO()):
            pb.cmd_dashboard(type("A", (), {"n": 10, "open": False})(), self.repo)
        with open(os.path.join(self.d, "logs", "prod", "dashboard.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("adder2", page)                     # gone from the registry, still on the dashboard
        self.assertIn(">deleted<", page)
        self.assertIn("lose it", page)


class GitGuardTest(unittest.TestCase):
    """Rule 9: Claude never changes dev or main. The current branch is faked, so no repo is needed."""

    def verdict(self, command, branch="claude/work", tool="Bash", agent=None):
        out = pb.git_guard({"tool_name": tool, "tool_input": {"command": command}, "cwd": "."},
                           branch_of=lambda cwd: branch, agent=agent)
        return out["hookSpecificOutput"]["permissionDecision"] if out else "allow"

    def test_agents_fetch_and_look_instead_of_pulling(self):        # CICD_BIBLE.md rule 1
        for agent in (None, "claude-code", "antigravity"):
            for cmd in ["git pull", "git pull origin dev", "git pull --rebase", "git status && git pull"]:
                self.assertEqual(self.verdict(cmd, branch="aarya/x", agent=agent), "deny", cmd)
            for cmd in ["git fetch origin", "python tools/cicd_gate.py incoming origin/dev", "git merge origin/dev"]:
                self.assertEqual(self.verdict(cmd, branch="aarya/x", agent=agent), "allow", cmd)
        self.assertIn("cicd_gate.py incoming", pb.git_violation(["git", "pull"], ".", lambda c: "aarya/x"))

    def test_only_the_user_waives_the_gate(self):
        for cmd in ['BROWNOUT_GATE_WAIVER="ship it" git push origin aarya/x', "export BROWNOUT_GATE_WAIVER=x",
                    '$env:BROWNOUT_GATE_WAIVER = "x"; git push origin aarya/x', "set BROWNOUT_GATE_WAIVER=x"]:
            self.assertEqual(self.verdict(cmd, agent="claude-code"), "deny", cmd)
        self.assertEqual(self.verdict("grep -n BROWNOUT_GATE_WAIVER tools/cicd_gate.py", agent="claude-code"), "allow")

    def test_claude_pushes_only_its_own_branches(self):
        for cmd in ["git push -u origin aarya/qa-start", "git push --set-upstream origin aarya/x",
                    "git push origin aarya/x:aarya/x", "git push origin HEAD:aarya/x",
                    "git push origin refs/heads/aarya/x", "git push --dry-run origin aarya/x"]:
            self.assertEqual(self.verdict(cmd, agent="claude-code"), "allow", cmd)
        for cmd in ["git push", "git push origin", "git push origin HEAD", "git push origin claude/x",
                    "git push origin aarya/x:dev", "git push origin aarya/x:refs/heads/main", "git push origin main",
                    "git push origin aarya/x main", "git push -f origin aarya/x", "git push -uf origin aarya/x",
                    "git push --force-with-lease origin aarya/x", "git push origin +aarya/x",
                    "git push origin :aarya/x", "git push --delete origin aarya/x", "git push --all origin",
                    "git push --tags origin", "git push origin v1.0", "git push --no-verify origin aarya/x",
                    "git push -o ci.skip origin aarya/x", "gh pr create --base dev --fill", "gh pr merge 3"]:
            self.assertEqual(self.verdict(cmd, agent="claude-code"), "deny", cmd)
        for agent in (None, "antigravity"):                 # everyone else still never pushes
            self.assertEqual(self.verdict("git push -u origin aarya/x", agent=agent), "deny", agent)

    def test_the_claude_hook_command_lets_claude_push(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        def run(command):
            old, pb.sys.stdin = pb.sys.stdin, io.StringIO(json.dumps({"tool_name": "Bash", "cwd": ".",
                                                                     "tool_input": {"command": command}}))
            try:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    pb.cmd_git_guard(None, type("R", (), {"root": d})())
                return buf.getvalue()
            finally:
                pb.sys.stdin = old
        self.assertEqual(run("git push -u origin aarya/x"), "")
        self.assertIn('"deny"', run("git push origin dev"))

    def test_denied(self):
        for cmd in ["git push origin main", "git push origin dev", "git push origin HEAD:main",
                    "git push origin claude/x:refs/heads/dev", "git push --force origin claude/x",
                    "git push -f", "git push origin +claude/x", "git push origin --delete claude/x",
                    "git push origin :claude/x", "git push --all", "git checkout main", "git switch dev",
                    "git checkout -B main", "git branch -D claude/x", "git branch -f dev HEAD",
                    "gh pr merge 12 --squash", "git status && git push origin main",
                    'git -C "C:\\Users\\aarya\\Brownout" push origin main', "git update-ref refs/heads/main HEAD"]:
            self.assertEqual(self.verdict(cmd), "deny", cmd)

    def test_on_a_protected_branch(self):
        for cmd in ["git commit -m wip", "git merge claude/x", "git reset --hard HEAD~1"]:
            self.assertEqual(self.verdict(cmd, branch="dev"), "deny", cmd)
            self.assertEqual(self.verdict(cmd, branch="main"), "deny", cmd)
            self.assertEqual(self.verdict(cmd, branch="claude/work"), "allow", cmd)

    def test_agents_never_push(self):
        for cmd in ["git push -u origin claude/prod-bible", "git push", "git push origin antigravity/x",
                    "gh pr create --base dev --fill"]:
            self.assertEqual(self.verdict(cmd), "deny", cmd)

    def test_allowed(self):
        for cmd in ["git status", "git log --oneline main..HEAD", "git diff dev", "git fetch origin",
                    "git checkout -b claude/prod-bible origin/dev", "git switch -c antigravity/x",
                    "git commit -m 'merge main later; push dev'", "git checkout main -- README.md",
                    "gh pr list", "echo git push origin main", "python tools/prod_bible.py check"]:
            self.assertEqual(self.verdict(cmd), "allow", cmd)
        self.assertEqual(self.verdict("git push origin main", tool="PowerShell"), "deny")


ALLOW = {"decision": "allow"}


class AntigravityHookTest(unittest.TestCase):
    """Antigravity's hook JSON (toolCall.args, camelCase) goes through the same checks."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        git(self.d, "init", "-q")
        write(self.d, "pkg/core.py", "def keep():\n    return 1\n")
        registry(self.d, {"id": "core", "title": "t", "why": "w", "status": "live", "version": "1.0.0",
                          "entry": ["pkg/core.py::keep"], "tests": ["pkg/core.py"], "run": "r", "docs": "d",
                          "changelog": [{"version": "1.0.0", "date": "2026-12-17", "note": "n"}]})
        self.repo = pb.Repo(self.d)
        self.addCleanup(self.repo.close)

    def agy(self, name, args, branch="antigravity/work"):
        payload = {"toolCall": {"id": "t1", "name": name, "args": args}, "cwd": self.d,
                   "hookEventName": "PreToolUse", "conversationId": "c"}
        return pb.agy_hook(payload, self.repo, branch_of=lambda cwd: branch)

    def test_commands(self):
        self.assertEqual(self.agy("run_command", {"CommandLine": "git push origin main"})["decision"], "deny")
        self.assertIn("rule 9", self.agy("run_command", {"CommandLine": "git push"})["reason"])
        self.assertEqual(self.agy("run_command", {"CommandLine": "git commit -m x"}, branch="main")["decision"], "deny")
        self.assertEqual(self.agy("run_command", {"CommandLine": "git status"}), ALLOW)
        self.assertEqual(self.agy("run_command", {"CommandLine": "python -m unittest"}), ALLOW)

    def test_full_write_that_drops_an_entry_point_asks(self):
        path = os.path.join(self.d, "pkg", "core.py")
        out = self.agy("write_to_file", {"TargetFile": path, "CodeContent": "def other():\n    pass\n"})
        self.assertEqual(out["decision"], "ask")
        self.assertIn("core: pkg/core.py::keep", out["reason"])
        self.assertEqual(self.agy("write_to_file", {"TargetFile": path, "CodeContent": "def keep():\n    return 2\n"}), ALLOW)

    def test_partial_edit_and_unrelated_files_pass(self):
        self.assertEqual(self.agy("edit_file", {"TargetFile": os.path.join(self.d, "pkg", "core.py"),
                                                "Instruction": "rename keep"}), ALLOW)
        self.assertEqual(self.agy("write_to_file", {"TargetFile": os.path.join(self.d, "notes.md"),
                                                    "CodeContent": "x"}), ALLOW)
        self.assertEqual(pb.agy_hook({"something": "else"}, self.repo), ALLOW)

    def test_broken_payload_still_states_a_decision(self):
        old, pb.sys.stdin = pb.sys.stdin, io.StringIO("not json")
        self.addCleanup(setattr, pb.sys, "stdin", old)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(pb.cmd_agy_hook(None, self.repo), 0)
        self.assertEqual(json.loads(buf.getvalue()), ALLOW)

    def test_install_keeps_other_hooks(self):
        os.makedirs(os.path.join(self.d, ".agents"))
        with open(os.path.join(self.d, ".agents", "hooks.json"), "w") as f:
            json.dump({"mine": {"Stop": [{"command": "echo hi"}]}}, f)
        path = pb.install_agy_hooks(self.d)
        with open(path) as f:
            cfg = json.load(f)
        self.assertIn("mine", cfg)
        self.assertEqual([g["matcher"] for g in cfg["prod-bible"]["PreToolUse"]], list(pb.AGY_TOOLS))


class RealRegistryTest(unittest.TestCase):
    def test_every_registered_case_exists_in_this_repo(self):
        repo = pb.Repo()
        try:
            reg = repo.registry()
            self.assertEqual(pb.validate(reg), [])
            problems = {c["id"]: pb.case_problems(c, repo.read) for c in reg["cases"]}
            self.assertEqual({k: v for k, v in problems.items() if v}, {})
        finally:
            repo.close()


if __name__ == "__main__":
    unittest.main()
