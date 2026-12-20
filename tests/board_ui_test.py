"""Drag and drop on the real board page, in a headless browser (Edge or Chrome; skipped if neither).
tests/board_selftest.js drags cards like a browser does and checks the result in the ledger."""

import glob
import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.board_test import ROOT, start_board

CANDIDATES = ["msedge", "chrome", "google-chrome", "chromium", "chromium-browser",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]


def find_browser():
    for c in [os.environ.get("BROWNOUT_BROWSER")] + CANDIDATES:
        if c and (shutil.which(c) or os.path.isfile(c)):
            return shutil.which(c) or c
    return None


@unittest.skipUnless(find_browser(), "no Edge or Chrome found (set BROWNOUT_BROWSER)")
class BoardDragDropTest(unittest.TestCase):
    def test_drag_and_drop_in_a_real_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, BROWNOUT_LEDGER=os.path.join(tmp, "ledger.jsonl"))
            for slug in ("alpha", "beta", "gamma"):
                subprocess.check_call([sys.executable, "-m", "tools.versions", "research", slug, "-m", f"{slug} q"],
                                      cwd=ROOT, env=env, stdout=subprocess.DEVNULL)
            with open(os.path.join(tmp, "board.json"), "w", encoding="utf-8") as f:
                json.dump({"planned": [{"version": "0.9.0", "notes": "fixture"}], "order": {}}, f)
            proc, url, _ = start_board(tmp, "--selftest")
            try:
                out = subprocess.run([find_browser(), "--headless=new", "--disable-gpu", "--no-first-run",
                                      "--no-default-browser-check", f"--user-data-dir={os.path.join(tmp, 'profile')}",
                                      "--window-size=1400,1600", "--virtual-time-budget=300000", "--dump-dom", url + "/"],
                                     capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
            finally:
                proc.kill()
                proc.wait()
                proc.stdout.close()
            dom = out.stdout
            self.assertIn('id="selftest-result"', dom, "the selftest did not finish:\n" + (out.stderr or dom)[-2000:])
            raw = dom.split('id="selftest-result">', 1)[1].split("</pre>", 1)[0]
            results = json.loads(html.unescape(raw))
            failed = [f"{r['name']}: {r['detail']}" for r in results if not r["pass"]]
            self.assertEqual(failed, [], "\n".join(failed))
            self.assertGreaterEqual(len(results), 20, [r["name"] for r in results])


if __name__ == "__main__":
    unittest.main()
