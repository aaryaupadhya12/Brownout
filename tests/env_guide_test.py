"""env-guide: Docs/ENV_GUIDE.html is built from a real run, and the example and template envs it teaches
from keep working (python -m src.mcp_core --list, --model fake). Offline, $0."""

import contextlib
import io
import json
import os
import re
import tempfile
import unittest

from src import mcp_core, registry
from src.run import fake_models, run_benchmark

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLE = os.path.join(REPO, "experiments", "example_lookup")
TEMPLATE = os.path.join(REPO, "experiments", "_template")


class TestExamples(unittest.TestCase):
    def test_example_honest_path_and_lucky_guess(self):
        trajs = run_benchmark(EXAMPLE, fake_models(registry.get(EXAMPLE)), out_dir=None)
        got = {t.task_id: (t.grader.reward, t.grader.signals["grounded"]) for t in trajs}
        self.assertEqual(got, {"acme-revenue": (1.0, True), "globex-net-income": (1.0, False)})

    def test_template_runs_as_is(self):
        [t] = run_benchmark(TEMPLATE, fake_models(registry.get(TEMPLATE)), out_dir=None)
        self.assertEqual((t.grader.reward, t.ended_by), (1.0, "submit"))

    def test_list(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            mcp_core.main(["--folder", EXAMPLE, "--list"])
        text = out.getvalue()
        self.assertIn("submit_answer(answer)  [ends the episode]", text)
        self.assertIn("2 tasks: acme-revenue, globex-net-income", text)


class TestGuidePage(unittest.TestCase):
    def test_build(self):
        from tools import env_guide
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "guide.html")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                env_guide.main(["--out", path])
            with open(path, encoding="utf-8") as f:
                page = f.read()
        self.assertIn("inproc/http/stdio agree: yes", out.getvalue())
        self.assertEqual(re.findall(r"@@\w+@@", page), [])
        ids = re.findall(r'\sid="([\w-]+)"', page)
        self.assertEqual(len(ids), len(set(ids)), "duplicate element ids")
        mark = 'id="trace-data">'
        start = page.index(mark) + len(mark)
        data = json.loads(page[start:page.index("</script>", start)])
        self.assertEqual(len(data["episodes"]), 2)
        stages = {f["stage"] for e in data["episodes"] for f in e["frames"]}
        lit = set(re.findall(r'data-stage="(\w+)"', page))
        self.assertEqual(stages, lit, "every pipeline box should light up at some step")
        self.assertIn("Mcp-Name: list_docs", page)


if __name__ == "__main__":
    unittest.main()
