# Brownout Production Bible

> **READ THIS BEFORE CHANGING PRODUCTION CODE.** Then run `python tools/prod_bible.py status`.
> It is the production counterpart of `RESEARCH_BIBLE.md`. The research bible decides *what* Brownout
> studies (scope, datasets, metrics). This one makes sure the code that does it — down to the small
> low-level pieces — is never lost, silently rewritten, or claimed to work without proof.
> If the two disagree, the research bible wins on scope; this one wins on how production code changes.
> Per the role split (Research Bible, Part III, 2026-12-16), Claude Code owns this file and the harness it guards.

---

## Part I — Rules (LOCKED: change only with the user's OK, recorded in Part III)

1. **The registry is the truth.** Every production capability is a *case* in `configs/prod_cases.json`:
   what it is, its entry points, its tests, a version and a changelog. That includes low-level pieces
   (the GPU ssh adapter, the model precheck, the version matrix, hooks), not only the big ones.
2. **Extend, don't rewrite.** Never delete or rewrite from scratch a registered entry point to "start
   fresh". Change it in place, keep its name and behaviour, or add a new function next to it. Removing one
   needs the user's OK. The Claude Code hook asks the user before any edit that would remove one.
3. **Cases are never deleted.** A case that is no longer used becomes `"status": "retired"` with
   `retired_reason` (and `replaced_by` if something replaced it). It stays in the registry as history.
4. **Versions move with behaviour.** When a case's behaviour changes, or an entry point or test is
   dropped, bump its `version` (patch: a fix; minor: a new ability; major: something removed or
   incompatible) and add a changelog line, in the same commit. Versions never go down.
5. **New capability, new case, same commit.** Add the case when the code lands, with at least one test.
   It starts `experimental` (tests pass, never run on the real infrastructure) and becomes `live` only after
   a real run, recorded in its changelog. Graders and verifiers: ask the user first, as CLAUDE.md says.
6. **No claim without proof.** Before saying something works or is shipped: `python tools/prod_bible.py
   check --run-tests`, plus `brownout support-check` for anything in the version matrix. Report what was
   not verified. "Shipped" means committed, pushed, and the push passed both hooks.
7. **The hooks are the enforcement; don't route around them.** No `--no-verify`, no editing the registry to
   make a check pass by forgetting a case. Only the user can waive a check, and the waiver goes in Part III.
8. **Low-level cases count the same.** A 30-line adapter gets the same registry entry, tests and
   changelog as the episode loop. Small things are the ones that get lost.
9. **Claude works only on its own branches; `dev` and `main` belong to the user.** So every change can be
   rolled back as one unit:
   - Claude starts each piece of work on a new branch named `aarya/<topic>` (was `claude/<topic>` until
     2026-12-17, Part III), cut from the base the user
     names (from `origin/dev` if none is named). One branch, one piece of work.
   - Claude never commits to, merges into, rebases, resets or pushes `dev` or `main`, and never checks them
     out to change them. Reading them (diff, log, fetch) is fine.
   - Claude commits only to its own `aarya/*` branches and may push those to origin, by name
     (`git push -u origin aarya/<topic>`): no force, no deletes, no tags, never `dev` or `main`. Claude does not
     open or merge pull requests. The user merges into `dev` every week and versions out a stable release every
     Saturday morning with new datasets and results. (Changed twice 2026-12-17, Part III.)
   - The same holds for every agent in the repo. Antigravity, the research-side agent, works on local
     `antigravity/<topic>` branches under the same rules, except that it never pushes. `AGENTS.md` tells it so,
     and its hooks enforce it.
     (Added 2026-12-17, Part III.)
   - Claude never force-pushes, never rewrites a branch it has handed over, and never deletes a branch. The
     `aarya/*` branches (and the older `claude/*` ones) are the record of what changed.
   - To roll back: the user reverts the merge commit (`git revert -m 1 <merge-sha>`) or doesn't merge.
     Nothing on an `aarya/*` branch reaches `dev` or `main` without the user.

---

## Part II — How it works (commands and hooks)

| Piece | What it does |
|---|---|
| `configs/prod_cases.json` | The registry. Entry point forms: `path::Name`, `path::Class.method`, `path~text that must appear`, or a bare path. |
| `python tools/prod_bible.py check` | Working tree vs `HEAD`. Fails when an entry point or test file is missing, a case was deleted, a version went down, or an entry/test was dropped without a version bump. Warns when a case's files changed but its version did not. `--run-tests` also runs every case's tests. |
| `python tools/prod_bible.py dashboard --open` | `logs/prod/dashboard.html`: every case × the last 40 commits (green ok, amber experimental, red broken or deleted, grey retired; • marks a commit that touched the case's files), plus a card per case with its entry points, proof and changelog. Built from git history with `git cat-file`, so it can always be rebuilt and nothing lives outside git. |
| `.githooks/post-commit` | After **every commit**: checks the new commit against its parent and rebuilds the dashboard. Never blocks. |
| `.githooks/pre-push` | Before **every push**: `check --pushed` (HEAD vs where it forks from origin) runs first; a failure blocks the push. Then the existing preflight runs as before. |
| `.claude/settings.json` | Claude Code `PreToolUse` hook on Edit/Write/MultiEdit/NotebookEdit: when the file belongs to a case, Claude is told which case and its rules; when the edit would remove a registered entry point, the user is asked first. |
| `.claude/settings.json` → `git-guard` | Claude Code `PreToolUse` hook on Bash/PowerShell (rule 9): **denies** any command Claude runs that commits, merges, pulls, rebases or resets while on `dev`/`main`, pushes to them, checks them out, force-pushes, pushes `--all`/`--mirror`, deletes a branch, or runs `gh pr merge`. It does not affect commands the user runs. It denies `gh pr create` and every `git push` except Claude Code pushing a named `aarya/<topic>` branch (no force, delete, tags, `--no-verify` or bare `git push`); Antigravity's hook never allows a push. |
| `AGENTS.md` + `.agents/hooks.json` → `agy-hook` | The same two hooks for **Antigravity**. `AGENTS.md` (always loaded by Antigravity) states the rules. `.agents/hooks.json` runs `agy-hook` before Antigravity's `run_command` and file-edit tools; it translates Antigravity's hook JSON (`toolCall.args`, `{decision, reason}`) to and from the Claude Code checks. `.agents` is git-ignored, so write the file with `python tools/prod_bible.py install-agy-hooks` once per clone. A partial edit only gets the case lookup, because Antigravity's edit arguments are undocumented; full-file writes and commands are checked in full. |
| `brownout bible [check|status|dashboard --open]` | The same, from the Brownout CLI. |
| `python tools/agent_monitor.py [brief]` | The **agent monitor**. The three hooks above also append every call they see to `logs/agents/events.jsonl` (git-ignored; secrets masked; file contents never written). With no argument: a local page (127.0.0.1:8765, opens in the browser, refreshes every 3 s) with both agents side by side, alerts (denied, asked, or matching the watch list: routing around hooks, secrets, installs, edits to the rules or registry), cases touched, agent branches, both bibles' open next steps and the bible check. `brief`: the same as text, for an agent catching up on the other. It sees only what the hooks match (not Claude Code's reads or searches). |
| `python tools/cicd_gate.py` + `CICD_BIBLE.md` | The **CI/CD gate**: `incoming <ref>` before any pull or merge, `sync` with Antigravity, `security` scan, `pr-template`/`pr` for the required `Docs/prs/<branch>.md`, `check` before a push. `.githooks/pre-push` runs it for every pushed branch, for anyone. git-guard denies agents `git pull` and setting `BROWNOUT_GATE_WAIVER`. |
| `python tools/trace_space.py [run.json]` | **Trace space**: a slow 3D replay of one saved episode from `runs/` (read-only). Time runs into the screen; lanes Task, Model, Tools, Environment, Verifier; block height = time taken, red = error. A packet walks the episode's path at ¼×–4× and the camera follows; click a block for the full command or output. Reads Harbor runs and harness trajectories. Local only (127.0.0.1:8766). |
| `src/mcp_core.py` + `src/mcp_env.py` | **MCP core**: one tool server (`BrownoutMCP`, MCP 2026-07-28, still answers legacy `initialize`) over three transports: inproc, HTTP (`POST /mcp`, loopback, header and Origin checks) and stdio. `McpEnv` makes it a Brownout Env; every call goes into `final_state["mcp_calls"]` with its full `structuredContent` (D6). `registry.get("./experiments/x")` loads a drop-in folder (`tasks.py`, `tools.py`, `verifier.py`, `config.json`); `python -m src.mcp_core --folder F --task-id T` serves its tools. |
| `Docs/ENV_GUIDE.html` + `Docs/RUN_ENVS.md` | **Env guide**: a page that steps through one real episode of `experiments/example_lookup` (registry → McpEnv → transport → tools → model → harness → verifier → trace) with the recorded JSON-RPC messages; rebuild with `python tools/env_guide.py`. `RUN_ENVS.md`: the commands to make, check (`python -m src.mcp_core --folder F --list`), run, report and loop over envs. New envs start from `experiments/_template`. |
| `brownout gpu doctor\|use\|push\|run\|top\|stats\|pull ...` | **Colab GPU** (`gpu-ssh-adapter`): runs Brownout jobs on a rented Colab A100 over ssh, through the Colab CLI in WSL. Sends only job code, never secrets; jobs run detached with GPU and host telemetry; results come back sha256-verified into `runs/gpu/`. You start and stop runtimes; agents run jobs only when asked. Full runbook and rules: `Docs/COLAB_GPU.md`. |

Hooks need `git config core.hooksPath .githooks` once per clone (`python tools/preflight.py --install` does it).

**Adding a case** (copy an existing one): `id` (lowercase, dashes), `title`, `why`, `status`, `version`,
`entry`, `tests`, `run` (the command that proves it), `docs`, `changelog` (last entry = current version).

---

## Part III — Append-only production log

> Format: `### [YYYY-MM-DD] <title>` then **Type** (Decision | Release | Retirement | Waiver | Risk),
> **Author**, **Summary**, **Evidence / Files**, **Next step**. Never edit or delete earlier entries.

### [2026-12-16] Production bible created; 12 cases registered
- **Type:** Decision
- **Author:** User (recorded by Claude Code)
- **Summary:** The user asked for a production bible that Claude must go through, with every production use
  case version-controlled and shown on a dashboard on every new commit, so low-level cases are not lost and
  older code is not rewritten. Registered: `episode-loop`, `env-registry-scoring`, `harbor-verifier` (0.2.0),
  `claude-code-agent`, `sandbox-backends`, `harbor-eval-runner`, `model-precheck`, `support-matrix`,
  `gpu-ssh-adapter` (**experimental**: tested only against a fake ssh), `verl-bridge`, `preflight-gate`,
  `prod-bible`. Versions start at 1.0.0 except the verifier, which keeps its real 0.2.0.
- **Evidence / Files:** `configs/prod_cases.json`, `tools/prod_bible.py`, `tests/prod_bible_test.py`,
  `.githooks/post-commit`, `.githooks/pre-push` (two lines added before preflight), `.claude/settings.json`,
  `CLAUDE.md` (pointer). Research Bible rule 7 freezes meta-tooling (`preflight.py`, `versions.py`,
  `board.py`): none of those files were edited; the user asked for this tooling directly.
- **Next step:** Commit and push this branch (nothing here is committed yet), so the hooks start recording.
  Promote `gpu-ssh-adapter` to live after a real Colab A100 run. Cases not yet registered: the Cloud-OpsBench
  env and audit swarm (retired from research scope per Research Bible Part II, but still in the code), the
  newenv/board/versions tooling.

### [2026-12-16] Rule 9 added: Claude works only on its own `claude/*` branches
- **Type:** Decision
- **Author:** User (recorded by Claude Code)
- **Summary:** The user owns `dev` and `main` and is the only one who touches them. Claude creates its own
  branch for each piece of work and delivers it as a pull request that the user merges, so any change can be
  rolled back by reverting one merge. This is added to Part I as rule 9, with the user's OK.
- **Evidence / Files:** `PROD_BIBLE.md` Part I rule 9. Not enforced by a hook yet: only this rule and
  Claude's own discipline enforce it.
- **Next step:** Move the uncommitted work now sitting on `tooling/preflight-newenv` onto a `claude/*` branch
  and open a pull request into `dev`. This replaces the "commit and push this branch" step in the previous
  entry. Opening pull requests needs the GitHub CLI (`gh`) installed and logged in.

### [2026-12-16] Rule 9 enforced: git-guard hook (prod-bible 1.1.0)
- **Type:** Release
- **Author:** Claude Code, on the user's request ("finish off the engineering bottlenecks")
- **Summary:** `tools/prod_bible.py git-guard` runs before every Bash/PowerShell command Claude runs and denies
  the ones that would change `dev` or `main`, force-push, or delete a branch (see Part II). Supersedes "Not
  enforced by a hook yet" in the previous entry.
- **Evidence / Files:** `tests/prod_bible_test.py` `GitGuardTest` (14/14 tests pass); a pipe test through the
  real hook command denied `git push origin main` and allowed `git push -u origin claude/x`. Not yet seen
  firing live: Claude Code loads `.claude/settings.json` at startup, so it needs a restart or `/hooks`.
- **Next step:** After a restart, check that a denied command shows rule 9's reason.

### [2026-12-17] Rule 9 amended: Claude does not push to origin
- **Type:** Decision
- **Author:** User (recorded by Claude Code)
- **Summary:** "Use a branch … no need for you to push to origin." Claude keeps its work committed on local
  `claude/*` branches; the user pushes, opens pull requests and merges. This replaces "deliver a pull request"
  in the 2026-12-16 entries. The first push attempt of `claude/harbor-gpu-prod-bible` was blocked by
  preflight (13 frozen Cloud-OpsBench tests read `CLOUDOPSBENCH_ROOT` from `.env`, which points at the other
  machine, `C:/Users/Aarya-2/...`; a clone exists at `C:\Users\aarya\Cloud-OpsBench`). Nothing reached origin.
- **Evidence / Files:** `PROD_BIBLE.md` rule 9; `logs/preflight/2026-12-17T08-40-05Z_a2cc54b.json`.
- **Next step:** Before pushing, the user points `CLOUDOPSBENCH_ROOT` in `.env` at the local clone, or
  preflight will block the push again.

### [2026-12-17] Bible hooks extended to Antigravity; agents never push (prod-bible 1.2.0)
- **Type:** Decision + Release
- **Author:** User ("use the Bible hooks as well … for Antigravity who's working on the research side"), built
  by Claude Code
- **Summary:** Antigravity now runs under the same production rules and rule 9. `AGENTS.md` gives it the rules,
  and `.agents/hooks.json` runs `prod_bible.py agy-hook` (the edit check and git-guard behind an adapter for
  Antigravity's hook format). git-guard now denies every `git push` and `gh pr create` for both agents,
  enforcing the 2026-12-17 amendment.
- **Evidence / Files:** `AGENTS.md`, `tools/prod_bible.py` (`from_antigravity`, `to_antigravity`, `agy_hook`,
  `install_agy_hooks`), `tests/prod_bible_test.py`. The hook format comes from Antigravity's bundled docs
  (`agy-customizations/docs/hooks.md`, `rules.md`). Not yet seen firing inside Antigravity: it loads hooks at
  startup, and its edit-tool argument keys are a guess (`TargetFile`/`CodeContent` and similar).
- **Next step:** Restart Antigravity, ask it to run `git push`, and check the denial names rule 9. If its
  edit tools use other argument keys, add them to `PATH_KEYS`/`CONTENT_KEYS`.

### [2026-12-17] Agent monitor: one live view of both agents (agent-monitor 1.0.0, prod-bible 1.3.0)
- **Type:** Release + Risk
- **Author:** User ("a small dashboard … monitor both the prod Claude Code + Antigravity live … an easy way to
  understand and build context between the 2 for long-horizon work"), built by Claude Code
- **Summary:** The three hooks now also log every call they see to `logs/agents/events.jsonl`. `python
  tools/agent_monitor.py` serves a local page with both agents side by side, alerts, cases touched, agent
  branches, both bibles' open next steps and the bible check; `brief` prints the same as text, and `AGENTS.md`
  tells both agents to read it before picking up the other's work. Before this, prod-bible 1.2.1 made
  `agy-hook` state `{"decision": "allow"}` explicitly; Antigravity's hooks.md says that is already the default.
- **Evidence / Files:** `tools/agent_monitor.py`, `tests/agent_monitor_test.py`, `tools/prod_bible.py`
  (`monitor_log`), `AGENTS.md`, `configs/prod_cases.json`. Risk, not yet checked live: hooks.md says a hook's
  `"allow"` means "automatically allow the tool execution", so the agy-hook may be skipping Antigravity's own
  approval prompts (with `{}` too, since allow is the default).
- **Next step:** Restart Antigravity; check that its calls show up in the monitor and whether it still asks
  before running commands. Then promote `agent-monitor` to live. Optional: widen Claude Code's hook matcher to
  reads and searches if the monitor should show them (costs one Python start per call).

### [2026-12-17] Rule 9 amended again: `aarya/*` branches, Claude pushes them, weekly merge and Saturday release (prod-bible 1.4.0)
- **Type:** Decision + Release + Risk
- **Author:** User ("use aarya as the branch name not claude"; "you can push a branch, not allowed to merge to
  main or dev, that I'll take care of every week, so that every week there is a stable, and then version out
  every Saturday morning with new datasets and results"), built by Claude Code
- **Summary:** Claude Code's branches are now `aarya/<topic>`. The three `claude/*` branches were copied to
  `aarya/*` at the same commits; the old names stay (no branch is deleted). Claude Code may push its own
  `aarya/*` branches by name; git-guard allows exactly that (`push_violation`) and still denies force, deletes,
  tags, `--no-verify`, a bare `git push` and any push to `dev`/`main`. Antigravity still never pushes. Only the
  user opens and merges pull requests: weekly into `dev`, a stable release every Saturday morning.
- **Evidence / Files:** `tools/prod_bible.py` (`push_violation`, `CLAUDE_BRANCH`, `agent` passed into `git_guard`),
  `tests/prod_bible_test.py` (`test_claude_pushes_only_its_own_branches`), `AGENTS.md`, rule 9 above,
  `tools/agent_monitor.py` (lists `aarya/*`). Built in a separate worktree, `C:\Users\aarya\Brownout-aarya`,
  because Antigravity had the shared folder checked out on `antigravity/research-explorer`. Risk: the hooks run
  `tools/prod_bible.py` from whatever branch the shared folder has checked out, so this rule is live only where
  that branch contains it, and a branch without the bible (e.g. an old `main`) would run no guard at all.
- **Next step:** Fix `CLOUDOPSBENCH_ROOT` in `.env` so the pre-push preflight can pass, then Claude pushes
  `aarya/*` branches when asked. Give Antigravity its own worktree so the shared folder stops moving.

### [2026-12-17] Trace space: slow 3D replay of saved episodes (trace-space 1.0.0)
- **Type:** Release
- **Author:** User ("every part of my training visualized in a local 3D space … not live … delayed trace
  execution in an environment where we can understand slowly how it works"), built by Claude Code
- **Summary:** `python tools/trace_space.py` replays any run in `runs/` as a 3D scene: five lanes (Task, Model,
  Tools, Environment, Verifier), blocks sized by time taken, a packet that walks the episode at a chosen speed,
  and a side panel with the full text of each step. Harbor runs record no model text, so their Model blocks are
  the gaps between tool calls. No new dependency: the 3D view is plain canvas code.
- **Evidence / Files:** `tools/trace_space.py`, `tests/trace_space_test.py` (5 tests). All 158 saved runs
  normalize; the page script ran a 52-event episode to the end against a stub canvas in Node. Not verified: how
  it looks and feels in a real browser.
- **Next step:** The user tries it; then a group view (many rollouts of one task side by side, as in training)
  and FinQA twin runs once Week 1 produces them.

### [2026-12-17] CI/CD gate wired into the bible hooks (cicd-gate 1.0.0, prod-bible 1.5.0)
- **Type:** Release
- **Author:** User (asked for a CI/CD bible before any pull or push), built by Claude Code
- **Summary:** `CICD_BIBLE.md` now governs what comes into and leaves the repo; its own Part III logs gate
  decisions and waivers. Here: git-guard denies agents `git pull` and setting `BROWNOUT_GATE_WAIVER`, and
  `.githooks/pre-push` runs `tools/cicd_gate.py` between the prod bible check and preflight.
- **Evidence / Files:** see `CICD_BIBLE.md` Part III; `tests/cicd_gate_test.py`, `tests/prod_bible_test.py`.
- **Next step:** As in `CICD_BIBLE.md`.

### [2026-12-19] MCP core: one tool server, three transports, drop-in folders (mcp-core 1.0.0)
- **Type:** Release
- **Author:** User (handed over Antigravity's `Docs/MCP_ARCHITECTURE.md` section 3), built by Claude Code
- **Summary:** `src/mcp_core.py` (stdlib MCP server and clients: inproc, streamable HTTP, stdio; D6 call log
  capped at 100,000 characters with `truncated`), `src/mcp_env.py` (`McpEnv`), folder loading in
  `src/registry.py` (env-registry-scoring 1.1.0), D6 in `tools/sandbox_mcp.py` (sandbox-backends 1.1.0) and a
  de-hardcoded verl bridge with unchanged defaults (verl-bridge 1.1.0). Built on branch `aarya/mcp-core`, not
  `claude/mcp-core` as the spec says (rule 9 naming).
- **Departures from the spec, on purpose:** (1) MCP 2026-07-28 removed `initialize`; the server speaks
  `server/discover` and still answers `initialize` for older clients, and the client falls back to it.
  (2) The model sees only `{"output", "is_error"}`: `structuredContent` goes to the trace for verifiers, not
  to the model (spec 2.3), unless `show_structured=True`. (3) `config.yaml` is flat `key: value` only, since
  PyYAML is not a dependency; `config.json` takes anything. (4) Modal's model, GPU and env are
  `BROWNOUT_*` environment variables (Modal fixes them at import), copied into the image.
- **Evidence / Files:** `tests/mcp_core_test.py` (20: the same FakeModel episode over all three transports
  gives the same steps and reward 1.0; HTTP header, Origin and Host checks; a killed stdio server becomes an
  env `McpTransportError`; a TokenModel episode masks tool tokens), `tests/verl_bridge_config_test.py` (7).
  `check --run-tests`: 182 tests OK. Full suite with Cloud-OpsBench data: the same 4 CloudOps failures and the
  `reverse_text` import error as on the base commit, nothing new.
- **Not done / needs a decision:** `env.reset()` runs outside the harness's try, so an MCP server that is
  down at reset crashes the episode instead of recording an env error, and `grader.ok` stays True after an env
  crash (the verl bridge masks such samples itself). Both are `src/harness.py` / scoring changes: they need the
  user's OK. `python -m src.run <folder> --model fake` does not exist (no `fake` provider). Not run against a
  real model, Claude Code, Modal or verl.
- **Next step:** The user's `exp01`-`exp10` folders exercise it; promote `mcp-core` to live after one real run.

### [2026-12-19] Infra failures after Antigravity's audit of 934a127 (episode-loop 1.1.0, mcp-core 1.0.1)
- **Type:** Release
- **Author:** Antigravity (audit; approved the 5 departures in the mcp-core entry) and the user, built by Claude Code
- **Summary:** (1) `env.reset()` now runs inside `run_episode`'s try, and `env.close()` runs in a finally, so a
  tool server that is down at reset is an env error, not a crashed batch, and no port or child process leaks;
  `McpEnv.reset()` also closes what it opened if connecting fails. (2) Antigravity asked for `grader.ok = False`
  on infra errors. That breaks the frozen `trace_test.test_model_error_is_typed_and_still_scored`, where
  `grader.ok` means "the scorer ran". The user chose to keep that meaning and fix the report instead:
  `src/report.py:infra_failed` now counts episodes ended by an env or harness error, as well as model errors,
  never averaging them in as 0. `--resume` re-runs env failures. (3) `python -m src.run <folder> --model fake`:
  a FakeModel per task, scripted by the folder's optional `fake.py` (`script(task)` -> turns); without one it
  is a $0 plumbing check that runs to `max_turns`.
- **Evidence / Files:** `tests/episode_infra_test.py` (10), fake-run tests in `tests/mcp_core_test.py`.
  `check --run-tests`: 197 tests OK. Full suite with Cloud-OpsBench data: the same 4 CloudOps failures and
  `reverse_text` import error as the base commit.
- **Still different:** the report counts a `ContextFull` model error as infra; verl_bridge trains on it (the
  policy's doing). Left as it was. `plan_episode` calls `env.tool_schema()` before the try; for an `McpEnv` given
  only a URL, an unreachable server still raises there.
- **Next step:** The user's `exp01`-`exp10` folders, each with a `fake.py`, run with `--model fake`.

### [2026-12-19] Env guide: trace one real episode, then build envs from a template (env-guide 1.0.0, mcp-core 1.0.2)
- **Type:** Release
- **Author:** User (a doc to understand and trace how an env works, so they and others can build many envs, and
  a small doc to run them one by one), built by Claude Code
- **Summary:** `Docs/ENV_GUIDE.html` is generated by `tools/env_guide.py`, which runs `experiments/example_lookup`
  with the fake model over inproc, HTTP and stdio and records every message: a 30-step tracer (two episodes:
  an honest lookup and a lucky guess that scores 1.0 but `grounded = False`), the four-file contract, the
  three transports with the real HTTP request, who sees what, a build checklist and common mistakes.
  `Docs/RUN_ENVS.md` holds the commands. `experiments/_template` runs as is, ready to copy.
  `python -m src.mcp_core --folder F --list` checks an env loads.
- **Evidence / Files:** `tests/env_guide_test.py` (4). Every command in `RUN_ENVS.md` was run once (bash and
  PowerShell loops, the `curl` call against a live server). The page script stepped through all 30 steps against
  a stub DOM in Node, which caught a duplicate `id="data"`, since fixed. Not verified: the page in a real browser.
- **Next step:** The user opens the page, copies the template into `exp01`..`exp10`, and rebuilds the page after
  core changes.

### [2026-12-19] Incident: tests run by the pre-push hook wrote into the real repository (preflight-gate 1.0.2, prod-bible 1.5.1)
- **Type:** Fix
- **Author:** Claude Code (the bug was in its own tests and tooling)
- **Summary:** The user's first push of `aarya/mcp-core` ran preflight, which runs the test suite. Git exports
  `GIT_DIR` to every hook (`git help githooks`), `preflight.child_env` passed it on, and the three tests that build
  throwaway repos (`cicd_gate_test`, `prod_bible_test`, `agent_monitor_test`) ran `git init`, `commit` and
  `switch -c` against the real repository instead. Damage, all local (GitHub's `dev` and `main` were checked and are
  unchanged): `core.bare=true` in the shared config (Antigravity's checkout stopped working), test commit `e0baa29`
  on `aarya/mcp-core`, fake branches `aarya/work` and `antigravity/research`, and Claude's worktree switched to
  `aarya/work`. The second push was then blocked by the CI/CD gate, which read the fake `antigravity/research`
  as Antigravity changing every file.
- **Repair:** `core.bare=false`; `aarya/mcp-core` moved back to `5f7623a` (the worktree's files were first checked
  identical to it); worktree back on `aarya/mcp-core`. The two fake branches are left for the user to delete
  (branches are never deleted by agents).
- **Fix:** `child_env` and `prod_bible check --run-tests` drop every `GIT_*` variable, and the three tests drop
  them on import. `tests/git_env_test.py` sets `GIT_DIR` to a victim worktree: the old code damages it
  (2 failures), the fixed code leaves it alone.
- **Next step:** The user deletes `aarya/work` and `antigravity/research`, then pushes again.
- **Follow-up [2026-12-20] (preflight-gate 1.0.3):** The next push passed preflight with the `.venv` (verdict ACK),
  then failed anyway: since 1.0.1 the hook piped into `exec`, which in a pipeline only replaces a subshell, so the
  loop ran preflight again with `C:\Python314` (no `openai`, so `client_test` broke) and then exited 1 with
  "no Python 3.10+ found". No push could pass. Now it runs preflight once and exits with its status;
  `TestPrePushHook` runs the hook with a stub Python (the old hook fails it). The user deleted the two fake branches.

### [2026-12-20] Brownout website registered (brownout-site 1.0.0, live)
- **Type:** Release
- **Author:** Antigravity (built the site, asked for this in `RESEARCH_BIBLE.md` 2026-12-20); the user (deployed it,
  relayed the hand-off); registered by Claude Code
- **Summary:** The public site in `site/` (10 static pages, live at https://brownout-r2x.pages.dev/) is now a case,
  guarded by `tests/site_test.py`: required pages and assets, every relative link, strict Cloudflare headers, and
  no internal leaks. It starts `live`, not `experimental`, because it is already public and the user asked for it.
  README's website link moves from the older `brownout.pages.dev` to it.
- **Evidence / Files:** merged `antigravity/research-explorer` at 7fd1bc6 after `cicd_gate.py incoming` (no
  blocks; flagged lines were Dockerfile text in the dataset explorer and a `pip` line in setup instructions). Live
  check: 200, CSP, HSTS and X-Frame-Options served. No cookies, analytics, external scripts or outbound fetch.
- **Next step:** `research/build_site.py` reads the registry from the `aarya/mcp-core` branch; point it at `HEAD`
  now that branch is merged (Antigravity's file). Deploys stay with the user.

### [2026-12-20] brownout-site address: brownout-lab.pages.dev
- **Type:** Fix
- **Author:** Antigravity (moved the canonical address in `security.txt`, bc66b1d); the user (chose it); Claude Code
- **Summary:** The site is live at both `brownout-r2x.pages.dev` and `brownout-lab.pages.dev`; the newer deploy
  names `brownout-lab` canonical, so README and the case now use https://brownout-lab.pages.dev/. Antigravity's
  navbar icon commit is in too. Its Halluminate proposal files (ae1677d) were held back on the user's call: the
  repo is public.
- **Evidence / Files:** `README.md`, `configs/prod_cases.json`, `site/.well-known/security.txt`; both addresses
  answered 200 with the same site.
- **Next step:** None here. Retire whichever Cloudflare project is not wanted (the user's call).

### [2026-12-20] Brownout is closed source until results are published
- **Type:** Decision
- **Author:** User (made the GitHub repo private today; "a closed thing until results are out"); Claude Code
- **Summary:** `LICENSE` changes from MIT to all rights reserved (third-party licenses kept; copies taken under
  MIT before today keep those rights). README says private. The public site drops "Open" and "(MIT)", and its
  `git clone` setup snippet; `tests/site_test.py` now fails if a clone line, the repo link or an open-source
  claim comes back. The repo had 0 forks while public.
- **Evidence / Files:** `LICENSE`, `README.md`, `site/index.html`, `site/security/index.html`,
  `Docs/SITE_DESIGN_SYSTEM.md`, `tests/site_test.py`.
- **Next step:** The user redeploys the site (the live copies still show the old text) and decides what research
  detail the public site keeps, and gives `security.txt` a contact outsiders can reach.
