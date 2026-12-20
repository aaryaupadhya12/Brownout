"""tools/newenv.py: naming, import depth, scaffold output. Offline, writes only to a temp dir."""

import json
import os
import tempfile
import unittest

from tools.newenv import STAGES, fix_imports, folder_hash, names_for, scaffold


class NewEnvTest(unittest.TestCase):
    def test_names(self):
        self.assertEqual(names_for("mimo-code"), ("mimo-code", "mimo_code", "MimoCode"))
        with self.assertRaises(SystemExit):
            names_for("Bad Name")

    def test_import_depth(self):
        src = "from ...registry import x\nfrom .env import y\n"
        self.assertEqual(fix_imports(src, 1), src)
        self.assertEqual(fix_imports(src, 2), "from ....registry import x\nfrom .env import y\n")

    def test_scaffold_writes_a_renamed_env_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_dir, test_path = scaffold("demo-x", "SystemEnv", "some/folder", envs_root=tmp, tests_dir=tmp)
            files = sorted(os.listdir(env_dir))
            self.assertEqual(files, ["BUILD.json", "DATASET.md", "__init__.py", "env.py", "smoke.py",
                                     "tasks.py", "verifier.py"])
            init = open(os.path.join(env_dir, "__init__.py")).read()
            self.assertIn('EnvSpec("demo-x", DemoXTasks, DemoXEnv, DemoXVerifier)', init)
            self.assertIn("from ....registry import", init)
            self.assertNotIn("Template", open(os.path.join(env_dir, "verifier.py")).read())
            build = json.load(open(os.path.join(env_dir, "BUILD.json")))
            self.assertEqual(build["dataset"]["root_env_var"], "DEMO_X_ROOT")
            test_src = open(test_path).read()
            for stage in STAGES[:-1]:
                self.assertIn(f"def test_{stage}(self)", test_src)
            with self.assertRaises(SystemExit):
                scaffold("demo-x", "SystemEnv", "some/folder", envs_root=tmp, tests_dir=tmp)

    def test_folder_hash_ignores_build_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "env.py"), "w").write("x = 1\n")
            before = folder_hash(tmp)
            open(os.path.join(tmp, "BUILD.json"), "w").write("{}")
            self.assertEqual(folder_hash(tmp), before)
            open(os.path.join(tmp, "env.py"), "w").write("x = 2\n")
            self.assertNotEqual(folder_hash(tmp), before)


if __name__ == "__main__":
    unittest.main()
