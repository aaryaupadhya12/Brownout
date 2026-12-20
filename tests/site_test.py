"""Offline integrity, link, security-header, and hygiene tests for site/.

Guards the public Brownout Cloudflare Pages website so pages, favicon,
security headers, low-latency rules, and leak hygiene are never silently lost.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, "site")

REQUIRED_FILES = [
    "index.html",
    "styles.css",
    "common.js",
    "effects.js",
    "data.js",
    "favicon.svg",
    "_headers",
    "robots.txt",
    os.path.join(".well-known", "security.txt"),
    os.path.join("security", "index.html"),
    os.path.join("blog", "index.html"),
    os.path.join("blog", "unconfirmed-passes-cloud-opsbench", "index.html"),
    os.path.join("benchmarks", "index.html"),
    os.path.join("dashboards", "index.html"),
    os.path.join("guide", "index.html"),
    os.path.join("research", "index.html"),
    os.path.join("versions", "index.html"),
    os.path.join("assets", "hero-exploded-core.svg"),
    os.path.join("assets", "blog-cloudops.svg"),
    os.path.join("assets", "blog-transplant.svg"),
    os.path.join("assets", "blog-mcp-2d.svg"),
    os.path.join("assets", "blog-redteam.svg"),
    os.path.join("assets", "blog-overlap.svg"),
    os.path.join("assets", "blog-ledger.svg"),
]

FORBIDDEN_PUBLIC_STRINGS = [
    "build_site",
    "D:\\",
    "D:/",
    "C:/Users",
    "aarya/",
    "Loaded directly",
    "Data synced",
    "Antigravity",
    "expected.json",
    "support_matrix.json",
    "prod_cases.json",
    "ledger.jsonl",
    "on-disk",
    "SynthID",
    "git clone",                     # closed source since 2026-12-20: no code links or open claims
    "github.com/aaryaupadhya12/Brownout.git",
    "Open RLM",
    "open-source",
    "open source",
    "Infrastructure (MIT)",
    "c2pa",
    "trainedAlgorithmic",
    "AGENTS.md",
    "RESEARCH_BIBLE",
    "fonts.googleapis",
    "backdrop-filter",
    "background-attachment: fixed",
    "feTurbulence",
]


class SiteIntegrityTest(unittest.TestCase):
    def test_required_pages_assets_and_security_files_exist(self):
        missing = [rel for rel in REQUIRED_FILES if not os.path.exists(os.path.join(SITE, rel))]
        self.assertEqual(missing, [], f"Missing required site files: {missing}")

    def test_all_relative_links_and_favicons_resolve(self):
        broken, root_rel, missing_favicon = [], [], []
        for base, _, files in os.walk(SITE):
            for fn in files:
                if not fn.endswith(".html"):
                    continue
                p = os.path.join(base, fn)
                with open(p, "r", encoding="utf-8") as f:
                    txt = f.read()
                if "favicon.svg" not in txt:
                    missing_favicon.append(os.path.relpath(p, ROOT))
                for m in re.finditer(r'(?:href|src)="([^"]+)"', txt):
                    u = m.group(1).split("#")[0]
                    if not u or u.startswith(("http://", "https://")):
                        continue
                    if u.startswith("/"):
                        root_rel.append((os.path.relpath(p, ROOT), u))
                    elif not os.path.exists(os.path.normpath(os.path.join(base, u))):
                        broken.append((os.path.relpath(p, ROOT), u))
        self.assertEqual(missing_favicon, [], f"HTML pages missing favicon.svg: {missing_favicon}")
        self.assertEqual(root_rel, [], f"Root-relative links break file:// preview: {root_rel}")
        self.assertEqual(broken, [], f"Broken relative links/assets: {broken}")

    def test_cloudflare_headers_valid_and_strict(self):
        with open(os.path.join(SITE, "_headers"), "r", encoding="utf-8") as f:
            txt = f.read()
        first_line = txt.lstrip().splitlines()[0]
        self.assertTrue(first_line.startswith("#"), "_headers must use # comments, not /* ... */")
        for required in [
            "Content-Security-Policy:",
            "Strict-Transport-Security:",
            "X-Frame-Options: DENY",
            "X-Content-Type-Options: nosniff",
            "Referrer-Policy: strict-origin-when-cross-origin",
            "Permissions-Policy:",
            "connect-src 'none'",
            "frame-ancestors 'none'",
        ]:
            self.assertIn(required, txt)

    def test_zero_internal_leaks_watermarks_or_gpu_stalls(self):
        hits = []
        for base, _, files in os.walk(SITE):
            for fn in files:
                p = os.path.join(base, fn)
                with open(p, "r", encoding="utf-8", errors="ignore") as f:
                    txt = f.read()
                for pat in FORBIDDEN_PUBLIC_STRINGS:
                    if pat.lower() in txt.lower():
                        hits.append((os.path.relpath(p, ROOT), pat))
        self.assertEqual(hits, [], f"Public hygiene / perf violations found: {hits}")


if __name__ == "__main__":
    unittest.main()
