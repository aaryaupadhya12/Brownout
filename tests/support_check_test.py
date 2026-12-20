"""tools/support_check.py with a fake `claude`/`git`, plus a guard that the real matrix still matches the code.

What these tests cannot show: that a new Claude Code release keeps the JSON keys ClaudeCodeAgent reads.
Only a paid episode shows that (Docs/SUPPORTED_VERSIONS.html, "Claude Code").
"""

import json
import os
import tempfile
import unittest

from tools.support_check import MATRIX, ROOT, check_all, claude_flags, current

CONTRACT = {"flags": ["-p", "--model", "--max-budget-usd", "--setting-sources"], "permission_mode_value": "dontAsk"}


def fake(outputs):
    return lambda cmd: outputs.get(cmd[0] + " " + cmd[1])


class SupportCheckTest(unittest.TestCase):
    def test_command_version_is_parsed(self):
        cmd = fake({"claude --version": "2.1.346 (Claude Code)\n"})
        check = {"kind": "command", "cmd": ["claude", "--version"], "pattern": r"([0-9]+\.[0-9]+\.[0-9]+)"}
        self.assertEqual(current(check, command=cmd), "2.1.346")

    def test_missing_command_is_none(self):
        check = {"kind": "command", "cmd": ["claude", "--version"], "pattern": "(.*)"}
        self.assertIsNone(current(check, command=fake({})))

    def test_file_constant_and_drift(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "v.py"), "w") as f:
                f.write('VERSION = "0.3.0"\n')
            m = {"components": [{"name": "x", "area": "a", "operated": "0.2.0",
                                 "check": {"kind": "file", "path": "v.py", "pattern": 'VERSION = "([0-9.]+)"'}},
                                {"name": "y", "area": "a", "operated": "1", "check": {"kind": "manual"}},
                                {"name": "z", "area": "a", "operated": "1",
                                 "check": {"kind": "package", "package": "no-such-package-xyz"}}]}
            status = {r["name"]: r["status"] for r in check_all(m, root=d)}
        self.assertEqual(status, {"x": "DRIFT", "y": "manual", "z": "missing"})

    def test_removed_flag_is_reported(self):
        helptext = "  --model <m>\n  --setting-sources <s>\n  --permission-mode (default, dontAsk)\n"
        self.assertEqual(claude_flags(CONTRACT, command=fake({"claude --help": helptext})), ["--max-budget-usd"])

    def test_all_flags_present(self):
        helptext = "--model --max-budget-usd --setting-sources --permission-mode dontAsk"
        self.assertEqual(claude_flags(CONTRACT, command=fake({"claude --help": helptext})), [])

    def test_real_matrix_matches_the_code(self):
        """Every file-pinned component in configs/support_matrix.json is what the code says now.
        If this fails, a pin changed in code without updating the matrix (or the reverse)."""
        with open(MATRIX, encoding="utf-8") as f:
            m = json.load(f)
        files = {"components": [c for c in m["components"] if c["check"]["kind"] == "file"]}
        drift = [r for r in check_all(files, root=ROOT) if r["status"] != "ok"]
        self.assertEqual(drift, [])

    def test_contract_flags_are_the_ones_agents_py_passes(self):
        with open(MATRIX, encoding="utf-8") as f:
            flags = json.load(f)["claude_code_contract"]["flags"]
        with open(os.path.join(ROOT, "src", "harbor", "agents.py"), encoding="utf-8") as f:
            src = f.read()
        used = set(__import__("re").findall(r'"(--?[a-zA-Z][\w-]*)"', src.split("def command", 1)[1].split("def ", 1)[0]))
        self.assertEqual(used, set(flags))


if __name__ == "__main__":
    unittest.main()
