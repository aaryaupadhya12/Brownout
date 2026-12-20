# Brownout website as a production case, closed source, plus Antigravity's research work

Branch `aarya/brownout-site` into `dev`. Cut from `origin/main` at 6656777, so against `dev` it also carries
`main`'s PR #16 merge and your README edit (2a0de73, 6656777); nothing in them is new to `main`.

## Summary
Antigravity's hand-off (`RESEARCH_BIBLE.md`, 2026-12-20), picked up by Claude Code:
- **Merged `antigravity/research-explorer` at 7fd1bc6** (18 commits) after `python tools/cicd_gate.py incoming
  7fd1bc6`. It brings the public website (`site/`, 10 static pages), `RESEARCH_BIBLE.md`, the Week-1 FinQA spec,
  the research docs and pages (dataset explorer, MCP architecture, RLM guides, SME notebook) and six scripts in
  `research/`.
- **Registered `brownout-site` 1.0.0, live**, backed by `tests/site_test.py`, so a page, the security headers or
  the favicon can't be lost silently. Live, not experimental: the site is already public and you asked for it.
- **Two later site commits from Antigravity** (cherry-picked, author kept): the favicon as the navbar icon, and
  `security.txt` naming https://brownout-lab.pages.dev/ as canonical.
- **README:** the website link moves from the older `brownout.pages.dev` to https://brownout-lab.pages.dev/ (the
  site is also live at `brownout-r2x.pages.dev`; you chose `brownout-lab`).
- **Closed source until results are published** (your decision; the repo is private from today): `LICENSE`
  moves from MIT to all rights reserved, README says private, and the public site drops "Open", "(MIT)" and its
  `git clone` setup snippet. `tests/site_test.py` now fails if any of those come back. The repo had 0 forks
  while public.

Commits:
- b5239c0 Closed source until results are published: LICENSE all rights reserved, no open claims on the site
- 31f4107 PR description: brownout-lab address, site commits taken, Halluminate files held back
- 669e22a brownout-site: use brownout-lab.pages.dev, the canonical address (README, registry)
- d189f27 site: point security.txt canonical URL to live https://brownout-lab.pages.dev/ (cherry-picked from bc66b1d)
- b17f08c site: use favicon.svg as navbar brand icon across all 9 pages for visual coherence (cherry-picked from 0791f0f)
- f9cfcc0 PR description for aarya/brownout-site (CICD_BIBLE.md rule 3)
- d614042 Register brownout-site 1.0.0 (live) and point README at brownout-r2x.pages.dev
- 73b9478 Merge Antigravity's research-explorer at 7fd1bc6: Brownout site, research bible and docs
- 7fd1bc6 site: add brownout side-eye lightbulb favicon, offline site_test.py, .gitignore hygiene & Claude Code prod-bible handoff
- cbeae61 site: launch-ready Taste+UIUX Pro Max redesign, 3D exploded view, ripples, high-key blog gallery, security headers & Miles/Nebius RLM roadmap
- dd9c4fd docs: add forensic nano-rlm gap analysis and 10x RLM post-training roadmap
- 83e3f3b research: add DeepMind-grade SME monograph and verified runnable MuSiQue RLM/abliterated recipe notebook
- 96ba924 docs: add Distributed RL under-the-hood and CausalProvenanceGRPO RLM reward-hacking blueprint
- 27aa52d research: add SHA-verified MuSiQue fetcher and frozen dev40 seed42 twin manifest
- 3ffcb22 docs: pin Prime Intellect nano-rlm/verifiers/prime-rl + MuSiQue + Qwen3.5-9B and add REPL/RLM bridge guide
- 045a252 research: add read-only secret and public-exposure audit script
- 6656777 Update README.md
- 2a0de73 Merge pull request #16 from aaryaupadhya12/dev
- 41b6f28 docs: add plain-English Google-Docs-ready Paper 1 + RLM ablations guide (A0-A4)
- b2bec4d research: lock Depth-1 RLM Context-RL vs Flat GRPO spec across FinQA/HotpotQA, HiL-Bench, and RSI-Audit (eval-only)
- 22ea7dd site: spotlight Brownout as a reward-hacking harness testing with both standard and abliterated models
- fc1ebcd site: switch all assets and links to relative paths (works on file://, localhost, and Cloudflare)
- 193a520 site: split 10 public benchmarks vs 2-paper research tab + add 2D Gradable Architecture walkthrough
- 16177c5 research: sign off aarya/mcp-core 1790562 audit and refresh site/data.js
- c1aa43b site: add Cloudflare-ready Brownout research website, findings post, versions & dashboards
- bfbfddb docs: add interactive MCP 2026 & 3-plane RL architecture dashboard
- 0978452 research: add 3-transport MCP 2026 architecture spec and inoculation study guide
- 7873187 research: add Research Bible, Week-1 FinQA spec, and reproducible Dataset Explorer

## Production cases
- brownout-site 1.0.0 (new, live): `site/` (10 pages, assets, `_headers`, `robots.txt`, `.well-known/security.txt`)
  and `research/build_site.py::main`, tested by `tests/site_test.py` (required files, every relative link,
  strict Cloudflare headers, no internal leaks). Docs: `Docs/SITE_DESIGN_SYSTEM.md`.

## Tests
`python tools/prod_bible.py check --run-tests` on 31f4107 plus the closed-source change (now b5239c0):

    Ran 208 tests in 19.010s

    OK (skipped=1)
    prod bible: 18 cases at working tree vs 31f41076: ok

## Security
- `PROD_BIBLE.md`: three Part III log entries (registration, address, closed source); Part I (the locked rules) is unchanged.
- `RESEARCH_BIBLE.md`: new here; Antigravity's research rules and decisions log. It governs research scope, not
  what agents may run, push or merge, and it changes no hook or setting.
- `configs/prod_cases.json`: adds the brownout-site case; no case removed, no version lowered.
- `Docs/DATASET_EXPLORER.html`: lines 475, 612 and 737 are `RUN curl ... | sh` lines from datasets' Dockerfiles
  that the explorer shows as text inside `<pre>` blocks (HTML-escaped). The page runs none of them.
- `site/index.html`: its setup snippet (`git clone` of the repo, `pip install`) is replaced by a line saying the
  source is private until results are published.
- `LICENSE`: MIT to all rights reserved. Third-party licenses (e.g. the vendored Cloud-OpsBench one) are kept, and
  it says copies taken under MIT before 2026-12-20 keep those rights (a license already granted can't be revoked).
- The site itself, which is public: static pages only. No cookies, analytics, external scripts or outbound fetch
  (CSP `connect-src 'none'`); every script is local. `_headers` sets HSTS, CSP, `X-Frame-Options: DENY`,
  nosniff, a strict referrer and permissions policy, all confirmed on the live site. `security.txt` points to
  GitHub security advisories, not an email. No email addresses, local paths or keys in `site/`.
- `research/*.py` (by Antigravity): `fetch_musique.py` and `pin_upstream_rlm.py` download from Hugging Face and
  GitHub at pinned commits when run by hand; `audit_exposure.py` only reads tracked files; `build_site.py` runs
  `git show` read-only and writes `site/data.js`. No test, hook or launcher runs them.
- `.gitignore`: ignores `.wrangler/` (Cloudflare's local folder) and `site_backup/`.

## Antigravity sync
- `antigravity/research-explorer` at bc66b1d: 1 commit not on this branch, ae1677d (Halluminate proposal plan),
  held back on your call because the repo is public. Its files stay on Antigravity's branch, untouched here:
- `Docs/EXPERIMENT_TRACKER_AND_RUN_LEDGER.md`: held back (proposal tracker).
- `research/halluminate_experiment_matrix.csv`: held back (proposal experiment matrix).
- `research/halluminate_dataset_registry.csv`: held back (dataset table with local `D:\` paths).
- Its two site commits after the hand-off are in (b17f08c, d189f27): `site/.well-known/security.txt` and the
  navbar icon in the 9 pages and `site/styles.css` now match Antigravity's branch exactly.
- `site/benchmarks/index.html`: identical to Antigravity's branch (navbar icon, cherry-picked).
- `site/blog/index.html`: identical to Antigravity's branch (navbar icon, cherry-picked).
- `site/blog/unconfirmed-passes-cloud-opsbench/index.html`: identical to Antigravity's branch (navbar icon, cherry-picked).
- `site/dashboards/index.html`: identical to Antigravity's branch (navbar icon, cherry-picked).
- `site/guide/index.html`: identical to Antigravity's branch (navbar icon, cherry-picked).
- `site/index.html`: identical to Antigravity's branch (navbar icon, cherry-picked).
- `site/research/index.html`: identical to Antigravity's branch (navbar icon, cherry-picked).
- `site/security/index.html`: identical to Antigravity's branch (navbar icon, cherry-picked).
- `site/versions/index.html`: identical to Antigravity's branch (navbar icon, cherry-picked).
- Reviewed with `python tools/cicd_gate.py incoming bc66b1d`: nothing blocked, nothing sensitive.

## Not verified
- The live sites still show the old text ("Open", MIT, `git clone`) until you redeploy from this branch; the old
  `brownout.pages.dev` shows an older version too.
- `security.txt` still points to GitHub security advisories, which outsiders can't reach on a private repo.
- Which commit each Cloudflare project serves; the live check was status, title, headers and `security.txt` only.
  Both addresses stay live until you retire one in Cloudflare.
- The research scripts and the SME notebook were reviewed for what they touch, not run (they download data).
- `research/build_site.py` reads the registry from the `aarya/mcp-core` branch; now that it is merged it should read
  `HEAD`. Left for Antigravity (its file); the case's test does not depend on it.

## Rollback
Revert the merge commit on `dev` (`git revert -m 1 <merge-sha>`). The site on Cloudflare Pages is deployed
separately and is unaffected by a revert in git.
