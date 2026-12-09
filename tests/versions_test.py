"""The version ledger (versions/ledger.jsonl) is append-only: every line links to the one before it."""

import os
import tempfile
import unittest

from tools import versions


class LedgerChainTest(unittest.TestCase):
    def test_repo_ledger_chain_is_intact(self):
        self.assertEqual(versions.verify(), [], "an old ledger entry was edited, removed or reordered")

    def test_editing_an_old_entry_breaks_the_chain(self):
        real = versions.LEDGER
        with tempfile.TemporaryDirectory() as tmp:
            versions.LEDGER = os.path.join(tmp, "ledger.jsonl")
            try:
                versions.append({"kind": "research", "id": "a", "notes": "first"})
                versions.append({"kind": "research", "id": "a", "notes": "second"})
                self.assertEqual(versions.verify(), [])
                with open(versions.LEDGER, encoding="utf-8") as f:
                    text = f.read()
                with open(versions.LEDGER, "w", encoding="utf-8", newline="\n") as f:
                    f.write(text.replace("first", "edited", 1))
                self.assertTrue(versions.verify())
                with self.assertRaises(SystemExit):          # nothing is appended to a broken chain
                    versions.append({"kind": "research", "id": "a", "notes": "third"})
            finally:
                versions.LEDGER = real

    def test_drift_flags_code_change_without_version_bump(self):
        base = {"envs": {}, "datasets": {}, "components": {"v.py:V": {"version": "1.0", "blob": "aaa"}}}
        now = {"envs": {}, "datasets": {}, "components": {"v.py:V": {"version": "1.0", "blob": "bbb"}}}
        self.assertEqual(versions.drift(base, now)["unbumped"], ["v.py:V"])


    def test_runs_are_summarized_by_group_and_hashed(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i, (reward, ok) in enumerate([(1.0, True), (0.0, True), (0.0, False)]):
                path = os.path.join(tmp, f"t{i}.json")
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"task_id": f"t{i}", "model_id": "m", "grader": {"reward": reward, "ok": ok},
                               "tracking": {"group_id": f"g{i}", "code": {"commit": "c", "dirty": False},
                                            "verifier": {"name": "v", "version": "1"}}}, f)
                paths.append(path)
            groups = versions.summarize_runs(paths)
            self.assertEqual(len(groups), 1)
            g = next(iter(groups.values()))
            self.assertEqual((len(g["files"]), g["n_error"], g["rewards"]), (3, 1, [1.0, 0.0]))


if __name__ == "__main__":
    unittest.main()
