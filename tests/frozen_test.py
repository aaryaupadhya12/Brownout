"""Frozen tests (tools/frozen_tests.json): once frozen, a test must keep passing and its file must not change."""

import unittest

from tools import preflight as pf

HEAD = pf.git("rev-parse", "HEAD")
FILE = "tests/frozen_test.py"


def manifest(tests=None, files=None):
    return {"tests": tests or {}, "files": files or {}}


class FrozenFileTest(unittest.TestCase):
    def setUp(self):
        self.blob = pf.git("rev-parse", "-q", "--verify", f"{HEAD}:{FILE}", check=False)
        if not self.blob:
            self.skipTest(f"{FILE} is not committed at HEAD yet")

    def test_unchanged_frozen_file_passes(self):
        m = manifest({"frozen_test.A.t": FILE}, {FILE: self.blob})
        self.assertEqual(pf.frozen_file_problems(m, m, HEAD), ([], []))

    def test_edited_frozen_file_is_a_hard_block(self):
        m = manifest({"frozen_test.A.t": FILE}, {FILE: "0" * 40})
        hard, ack = pf.frozen_file_problems(m, m, HEAD)
        self.assertEqual(len(hard), 1)
        self.assertIn("edited", hard[0])

    def test_deleted_frozen_file_is_a_hard_block(self):
        m = manifest({"gone.A.t": "tests/gone_test.py"}, {"tests/gone_test.py": "0" * 40})
        hard, _ = pf.frozen_file_problems(m, m, HEAD)
        self.assertIn("deleted", hard[0])

    def test_unfreezing_or_refreezing_needs_an_ok(self):
        base = manifest({"a.A.t": FILE, "a.A.u": FILE}, {FILE: "1" * 40})
        head = manifest({"a.A.t": FILE}, {FILE: self.blob})
        hard, ack = pf.frozen_file_problems(base, head, HEAD)
        self.assertEqual(hard, [])
        self.assertEqual(len(ack), 2)        # one test taken out, one file re-frozen


class FrozenRunTest(unittest.TestCase):
    frozen = manifest({"mod_a.T.test_1": "tests/mod_a.py", "mod_a.T.test_2": "tests/mod_a.py",
                       "mod_b.T.test_1": "tests/mod_b.py"})

    def res(self, ids, failed=(), skipped=()):
        return {"ids": list(ids), "failed": {t: "tb" for t in failed}, "skipped_ids": list(skipped)}

    def test_all_passing(self):
        hard, ack, due = pf.frozen_run_problems(self.frozen, ["mod_a"], self.res(["mod_a.T.test_1", "mod_a.T.test_2"]))
        self.assertEqual((hard, ack, due), ([], [], 2))

    def test_failure_is_a_hard_block(self):
        hard, _, _ = pf.frozen_run_problems(self.frozen, "all", self.res(
            ["mod_a.T.test_1", "mod_a.T.test_2", "mod_b.T.test_1"], failed=["mod_b.T.test_1"]))
        self.assertEqual(hard, ["frozen test failed: mod_b.T.test_1"])

    def test_missing_test_is_a_hard_block(self):          # deleted, renamed, or its module no longer imports
        hard, _, _ = pf.frozen_run_problems(self.frozen, ["mod_a"], self.res(["mod_a.T.test_1"]))
        self.assertEqual(len(hard), 1)
        self.assertIn("missing", hard[0])

    def test_skipped_needs_an_ok(self):
        hard, ack, _ = pf.frozen_run_problems(self.frozen, ["mod_b"], self.res(["mod_b.T.test_1"], skipped=["mod_b.T.test_1"]))
        self.assertEqual((hard, len(ack)), ([], 1))

    def test_only_tests_of_the_selected_modules_are_due(self):
        _, _, due = pf.frozen_run_problems(self.frozen, ["mod_b"], self.res(["mod_b.T.test_1"]))
        self.assertEqual(due, 1)


if __name__ == "__main__":
    unittest.main()
