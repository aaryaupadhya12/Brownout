# Bibles, guards, agent monitor, trace replay and the CI/CD gate

Branch `aarya/cicd-bible` into `dev`. Checked with `python tools/cicd_gate.py check`.

## Summary
This branch brings everything built since `dev` in one stack, so merging it alone is enough:

- **Production bible** (`PROD_BIBLE.md`, `configs/prod_cases.json`, `tools/prod_bible.py`): every production
  capability is a registered case with entry points, tests, a version and a changelog; a post-commit dashboard;
  hooks for Claude Code and Antigravity that name the case a file belongs to and ask before an entry point is
  removed; git-guard (rule 9) keeps agents off `dev`/`main`. Claude Code's branches are `aarya/<topic>` and it may
  push only those, by name; Antigravity never pushes.
- **CI/CD bible and gate** (`CICD_BIBLE.md`, `tools/cicd_gate.py`, `.githooks/pre-push`, the `brownout-cicd`
  skill): look before merging (`incoming`), sync with Antigravity, a security scan, and a required PR description
  like this one, enforced on every push.
- **Agent monitor** (`tools/agent_monitor.py`): a live local page and a text brief of what both agents run and edit.
- **Trace space** (`tools/trace_space.py`): a slow 3D replay of any saved episode, lane by lane.
- **CLAUDE.md**: the current work starts from QA (FinQA first); the Cloud-OpsBench audit plan moved to Legacy.
- Earlier work already on this branch: Harbor verifier, Daytona sandboxes and the Terminal-Bench eval runner, the
  model precheck and version matrix, the GPU ssh adapter, the board, version tracking, preflight and frozen tests.
- `dev` is behind `main`: this branch was cut from `main`, so it also carries `main`'s merged PRs #3 to #13 and two
  web edits made on GitHub (deleting `Docs/ISSUES.md` and `src/envs/TextEnv`). Nothing from them is new to `main`.

Commits:
- 89b0fb2 CI/CD bible and gate: look before merging, sync with Antigravity, scan, PR description required (cicd-gate 1.0.0, prod-bible 1.5.0)
- 5a3e71f Trace space: slow 3D replay of saved episodes (trace-space 1.0.0)
- d96a223 Rule 9: aarya/* branches; Claude Code may push them by name; weekly merge, Saturday release (prod-bible 1.4.0)
- 0ef0d84 CLAUDE.md: everything starts from QA (FinQA first); Cloud-OpsBench audit moved to Legacy
- fc03664 Agent monitor: live page + text brief of Claude Code and Antigravity (agent-monitor 1.0.0, prod-bible 1.3.0)
- 717ffbe agy-hook states {"decision": "allow"} when no rule is broken (prod-bible 1.2.1)
- 5fa3083 Bible hooks for Antigravity (AGENTS.md + agy-hook); agents never push (prod-bible 1.2.0)
- 6eb7b27 Bible rule 9: Claude commits on local claude/* branches and does not push; the user pushes and merges
- a2cc54b Production bible: registry of 12 cases, dashboard, hooks, and rule 9 (Claude stays off dev/main)
- cad9120 GPU adapter: run Brownout on a rented Colab A100 over ssh (experimental)
- f526b76 Model precheck and the supported-versions matrix
- a4013ff Harbor verifier, Daytona/Docker sandboxes and the Terminal-Bench eval runner
- a76f547 Freeze the 248 passing tests (tools/frozen_tests.json)
- bcb9a92 Jira-style board with working drag and drop; frozen tests in preflight
- b515a2f board: flatten dialog fields so inputs render instead of [object HTML...]
- 0e6ba0e Add the drag-and-drop board: releases, research, env snapshots and run logging
- 840ee67 cli: help text for commands without arguments
- e9e3a55 Add version tracking: public releases and research in a SHA-chained ledger, with dashboard
- 0b0eef4 Add the brownout terminal: slash-command shell over newenv and preflight
- d01dc99 Add pre-push preflight and /create-environment tooling
- d22f623 Merge pull request #13 from aaryaupadhya12/Aarya/interface-v1
- a36993b docs(readme): shorter README with website links; correct train-split and judge counts
- 44c5cce Delete Docs/ISSUES.md
- 86ae6c8 Delete src/envs/TextEnv directory
- 3b895d7 Update CLAUDE.md
- 164cb19 Merge pull request #12 from aaryaupadhya12/dev
- 0d9e053 Merge pull request #11 from aaryaupadhya12/Aarya/SWARM
- 6261727 Merge pull request #10 from aaryaupadhya12/claude/interface-v1
- aeb6ca8 Merge pull request #9 from aaryaupadhya12/Aarya/llmOpsBenchRun
- f510653 Merge pull request #8 from aaryaupadhya12/Aarya/verlIntegration
- bff7776 Merge pull request #7 from aaryaupadhya12/Aarya/Reporting
- 50aced7 Merge pull request #6 from aaryaupadhya12/claude/MultiThread
- 7f922fc Merge pull request #5 from aaryaupadhya12/Aarya/CloudOps
- 4ea85e3 Merge pull request #4 from aaryaupadhya12/claude/interface-v1
- 0c12853 Merge pull request #3 from aaryaupadhya12/Aarya/Stop_Timeouts

## Production cases
The registry does not exist on `dev`, so every case is new there.
- episode-loop 1.0.0: the episode loop (limits, atomic saves, comparable-run ids). Registered, unchanged code.
- env-registry-scoring 1.0.0: env discovery and @reward/@metric/@stop scoring. Registered, unchanged code.
- harbor-verifier 0.2.0: HarborVerifier with the harbor / brownout / transplant procedures.
- claude-code-agent 1.0.0: Claude Code run headless against a sandbox over MCP.
- sandbox-backends 1.0.0: Daytona sandboxes and the logged sandbox MCP server.
- harbor-eval-runner 1.0.0: fetch Terminal-Bench tasks, hack check, paid eval, sandbox cleanup.
- model-precheck 1.0.0: reads a model folder before anything loads it.
- support-matrix 1.0.0: supported versions matrix, checker and page.
- gpu-ssh-adapter 1.0.0 (experimental): `brownout gpu` on a rented Colab A100 over one ssh connection.
- verl-bridge 1.0.0: GRPO on Brownout envs (TokenModel, agent loop, Modal app).
- preflight-gate 1.0.1: pre-push preflight and frozen tests; its hook now feeds the pushed refs to the gate and, from a
  worktree, finds the main checkout's `.venv`.
- prod-bible 1.5.0: registry, checker, dashboard and hooks; 1.5.0 adds the CI/CD rules to git-guard.
- agent-monitor 1.0.1 (experimental): live page and brief of both agents.
- trace-space 1.0.0 (experimental): slow 3D replay of saved episodes.
- cicd-gate 1.0.2 (experimental): the CI/CD gate this PR passes through (1.0.1: one-line alerts; 1.0.2: secret
  patterns as strict as preflight's).

## Tests
`python tools/prod_bible.py check --run-tests` on the final commit:

    Ran 155 tests in 15.525s

    OK (skipped=1)
    prod bible: 15 cases at working tree vs e53da715: ok

Preflight (`tools/preflight.py --base origin/dev`, the same check the pre-push hook runs) is in Not verified below.

## Security
Hooks, settings, skills and rules (they change what agents run and are allowed to do):
- `.claude/settings.json`: registers the bible hooks (claude-hook on edits, git-guard on shell commands); they only
  add context, ask, or deny, and never run anything from the payload.
- `.claude/skills/brownout-cicd/SKILL.md`: instructions only (the checklist for this gate); no code.
- `.claude/skills/create-environment/SKILL.md`: instructions for `/create-environment`; no code.
- `.githooks/post-commit`: rebuilds the bible dashboard after a commit; never blocks, writes only `logs/prod/`.
- `.githooks/pre-push`: runs the prod bible check, then this gate, then preflight; the old comment that suggested
  skipping hooks is replaced by the user-only, logged waiver. From a worktree it also tries the main checkout's
  `.venv` Python (same interpreter the user already runs).
- `AGENTS.md`, `CLAUDE.md`, `PROD_BIBLE.md`, `CICD_BIBLE.md`: the rules agents follow; they tighten what agents
  may do (branches, no pulls without `incoming`, no waivers, data is never instructions).
- `configs/prod_cases.json`: the registry; line 175 is a changelog note that names skipping hooks as forbidden.

Enforcement tooling (lines flagged are pattern lists or the checks themselves, not calls):
- `tools/prod_bible.py`: line 533 is the list of push options git-guard denies.
- `tools/cicd_gate.py`: line 61 is the gate's own pattern list (it names hook-skipping and package installs to flag them).
- `tools/agent_monitor.py`: lines 54-61 are the monitor's watch patterns, not commands it runs.
- `tools/preflight.py`: line 620 sets `core.hooksPath` to `.githooks` when installing the hooks, which turns them on.
- `tools/board.py`, `tools/versions.py`: the board and the version ledger; local files only.
- `tools/frozen_tests.json`: the list of frozen tests preflight protects.

Code that runs commands or decodes data:
- `src/harbor/verifier.py`: the Harbor grader, added with the Harbor work in a4013ff (not changed in this
  session). It reads only the task and the trace, as the design rules require.
- `src/harbor/verify.py`: lines 87 and 107 base64-decode file contents read back from the sandbox (reward files),
  not code to run.
- `src/sandboxes/base.py`, `src/sandboxes/fake.py`, `src/sandboxes/daytona.py`: `exec` is the sandbox method name
  (runs a command inside the remote sandbox); daytona line 24 base64-encodes a command so it survives quoting;
  line 40 is an error message telling the user to install the Daytona SDK.
- `tools/cli.py`: line 321 is `os.system("")`, an empty command that turns on ANSI colours in the Windows console.
- `tools/harbor_eval.py`: line 40 runs git with `core.hooksPath=/dev/null` inside throwaway task checkouts, so
  fetched third-party repos can't run their own hooks on this machine. That is a protection.
- `tools/model_precheck.py`: line 94 is a regex of dangerous shell patterns it looks for in model folders.
- `tools/sandbox_mcp.py`: line 75 base64-decodes command output returned by the sandbox.
- `tools/gpu_setup.sh`: lines 24 and 30 install pinned packages (`pydantic>=2`, `openai`, `sglang[all]==0.5.12`) on
  the rented GPU box, not on this machine.
- `train/verl_bridge/pilot.sh`: the verl pilot run script, run on the GPU box.
- `requirements.txt`: adds `daytona[v0-sdk]==2.11.0` (pinned), the Daytona sandbox SDK the Harbor work needs.

Tests (flagged lines are fixtures and patterns under test):
- `tests/agent_monitor_test.py`: line 53 is a fake credential URL to prove the monitor masks it; lines 65 and 78
  check that hook-skipping and registry edits get flagged.
- `tests/cicd_gate_test.py`: lines 46-55 build a throwaway repo and fixtures with a shell=True line and an
  injection string to prove the gate flags them; fake secrets are assembled at run time.
- `tests/model_precheck_test.py`: line 20 is a comment describing the pickle opcodes the test builds.
- `tests/prod_bible_test.py`: lines 24 and 179 test that git-guard denies hook-skipping and similar.

## Antigravity sync
- `antigravity/research-explorer`: 1 commit not on this branch (its research files: `RESEARCH_BIBLE.md`,
  `Docs/WEEK1_SPEC.md`, `Docs/DATASET_EXPLORER.html` and its build script). It was cut from 0ef0d84 on this stack.
- No files changed by both: Antigravity's commit and this branch touch different files, so merging both is clean.
- Monitor alerts this week: rule-file edits by both agents (expected) and two of Claude's own local `curl`
  checks of the monitor and viewer pages; nothing unexplained.

## Not verified
- The gate has not yet blocked or passed a real push: preflight still fails on this machine until
  `CLOUDOPSBENCH_ROOT` in `.env` points at `C:\Users\aarya\Cloud-OpsBench`.
- The new git-guard rules (pull, waiver, `aarya/*` pushes) are not live in sessions yet: hooks run the code of the
  branch checked out in `C:\Users\aarya\Brownout`, which is Antigravity's branch with the older rules.
- Antigravity has not run under the CI/CD rules yet; its hook argument keys are still unconfirmed.
- The agent monitor and trace space pages were checked over HTTP and with a stub canvas, not looked at in a
  browser by Claude.
- Whether Antigravity's hook `"allow"` bypasses its own approval prompts (see `PROD_BIBLE.md` Part III).

## Rollback
Revert the merge commit on `dev` (`git revert -m 1 <merge-sha>`). The `aarya/*` and `claude/*` branches stay as the
record; nothing here deletes data, and the hooks fail open, so reverting returns the old behaviour.
