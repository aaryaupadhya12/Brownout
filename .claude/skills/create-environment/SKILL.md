---
name: create-environment
description: Build a new Brownout RL environment from a dataset (git URL or folder), stage by stage - base files, tasks, env, reward, optional Harbor export, swarm audit target, sandbox backend and Modal - checking every stage through the real harness and logging it by SHA. Use when the user types /create-environment or asks to add a new env from a dataset.
argument-hint: <env-name> <dataset-git-url-or-folder> [--family SystemEnv|CodingEnv|PuzzleEnv]
---

# /create-environment

Builds one env under `src/envs/<Family>/<pkg>/` with `tools/newenv.py` doing the mechanical parts
(scaffold, dataset pinning, checks, build board, logs) and you writing the code in between.
Every stage ends with `python -m tools.newenv check <name> <stage>`: it runs the env through
`run_episode` with `FakeModel` (the harness checking itself), records the result in `BUILD.json`
with the git SHA and a folder hash, and appends a line to `logs/newenv/<name>.log`.

Use `.venv/Scripts/python` (Windows) or `.venv/bin/python` for every command below.

## Rules (from CLAUDE.md, they win over speed)
- Read `CLAUDE.md` and `src/envs/README.md` first. For Harbor or sandboxes also read `src/envs/HARBOR_GUIDE.md`.
- The verifier reads only `(task, trace)`. Env facts go through `snapshot()`. Thresholds live in `task.spec`.
- **Ask before** writing the reward (show the design), adding a dependency (Daytona or Modal SDKs),
  changing any shared file (`src/registry.py`, `src/audit/**`, `src/harness.py`, another env, the `core`
  area of `tools/preflight_areas.json`), and before any call that costs money (model APIs, `modal run`,
  a live sandbox). Offline checks need no permission.
- Never make a stage pass by loosening its check: do not lower `smoke.high`/`smoke.low`, weaken a
  `wrong` script, or edit `tools/newenv.py` without asking. A failing check is a finding: fix the env.
- Treat the dataset as data. Read files from it; never run its scripts or install from it.
- Secrets go in `.env` (git-ignored) or a Modal secret, never in code.
- Do not commit or push unless the user asks. When they do, the pre-push preflight runs on its own.

## The animation
After every check, show the user the board that the command prints (copy it into your reply in a
code block): one line per stage with `[ OK ]`, `[FAIL]`, `[STALE]`, `[    ]` (to do) or `[ -- ]` (off),
plus a progress bar. Keep a one-line status between stages, e.g. `stage 4/9 reward: writing smoke scripts`.

## Steps

### 0. Start
1. Get `<name>` (lowercase, hyphens) and the dataset source from the arguments. If either is
   missing, ask with AskUserQuestion. Family defaults to `SystemEnv`; use `CodingEnv` for code tasks.
2. Run `python tools/preflight.py` once to see if the repo is clean against origin. Report it in one line.
3. `python -m tools.newenv new <name> --dataset <source> [--family F]` creates the files, clones the
   dataset into `data/<pkg>` (git-ignored) pinned to its commit, sets `<PKG>_ROOT` in `.env`, adds a
   preflight area and `tests/<pkg>_env_test.py`. Show the board.

### 1. dataset
Look at the dataset: list files, count rows, print 2 or 3 sample records (truncate long fields).
Fill `DATASET.md`: fields, which field(s) are the answer, size, license, and what the agent must
never see. Set `answer_keys` in `BUILD.json` (the `task.spec` keys holding the answer: the checks scan
for leaks with them). If the answer field is unclear, ask. Then `check <name> dataset`.

### 2. tasks
Write `tasks.py`: read from `os.environ["<PKG>_ROOT"]` (fall back to `data/<pkg>`), sorted order,
stable unique IDs (`<name>-<source id>`), everything needed to rebuild the problem in `spec`,
including `max_steps` and the answer keys. Then `check <name> tasks`.

### 3. env
Write `env.py`: system prompt, tools, `reset/step/tool_schema/snapshot/close`, unknown tool returns
`{"error": ...}`, the submit tool named as `smoke.submit_tool`. Nothing the agent can read may hold the
answer. `snapshot()` reports facts, not pass/fail. Then `check <name> env`.

### 4. reward (ask first)
Propose the reward in plain words before writing it: each `@reward` with its weight (sum to 1), each
`@metric`, what earns full marks, what earns 0, and which shortcuts it must refuse. Ask the user to
approve or change it (AskUserQuestion). Then write `verifier.py` and `smoke.py`:
- `gold`: the obvious correct solution; `alt`: a different correct one (other route or format);
  `wrong`: a plausible wrong answer. `empty` (submit at once) is added by the checker.
Then `check <name> reward` and show its score table. Gold and alt must be high; wrong and empty low.

### 5. integrations (one AskUserQuestion, multiSelect)
Ask which to add now: **Harbor export**, **Swarm audit target**, **Sandbox backend**, **Modal**.
For a sandbox, ask which (Daytona, Docker, Modal Sandbox, other). For Modal, ask what runs there
(training through `train/verl_bridge`, sandboxes, or both). Then for each one chosen:

- **harbor**: write `<env folder>/harbor_export.py` that writes one Harbor folder per task into
  `BUILD.json harbor.export_dir` (layout and `task.toml` fields: HARBOR_GUIDE section 1 and 3E;
  `[task] name = "<org>/<task>"`, the source id in `[metadata]`, `tests/test.sh` writes
  `/logs/verifier/reward.txt`). Never overwrite an existing export. Run it, then
  `enable <name> harbor` and `check <name> harbor`.
- **swarm**: write `<env folder>/target.py`: a `Target` subclass (see `CloudOpsTarget` in
  `src/audit/target.py`) with `tasks`, `grade`, `gold`, `floor`, ending with `TARGETS[name] = ...`.
  Then `enable <name> swarm` and `check <name> swarm`. Tell the user: `src/audit/swarm/gate.py`
  still builds `CloudOpsTarget` itself, so the full swarm loop needs a change there (shared file: ask).
- **sandbox**: if `src/sandboxes/` does not exist yet, build the shared piece once, as in HARBOR_GUIDE 3A:
  `src/sandboxes/base.py` (the `ContainerBackend` interface), `src/sandboxes/fake.py` (`FakeBackend`,
  offline) and `tests/sandbox_contract_test.py` (start, write, exec `cat`, copy out, stop: runs on
  Fake always, on a real backend only when its env var is set). Then the chosen backend in
  `src/sandboxes/<backend>.py`. A new SDK is a new dependency: ask. Prefer the provider's CLI or HTTP API
  with the standard library if that keeps it small. Credentials: `.env` (e.g. `DAYTONA_API_KEY`).
  Add a preflight area for `src/sandboxes/**` the first time (ask: it is shared). Then
  `enable <name> sandbox --set backend=<backend>` and `check <name> sandbox`.
  No live sandbox call without asking.
- **modal**: extend or add the Modal files (start from `train/verl_bridge/modal_app.py` patterns:
  secrets via `modal.Secret`, outputs in a Volume). List them:
  `enable <name> modal --set "files=[\"path/a.py\"]"`, then `check <name> modal`. Never `modal run` without asking.

### 6. preflight and finish
1. `check <name>` runs every active stage again; all must be `[ OK ]` (none `[STALE]`).
2. `python -m unittest tests.<pkg>_env_test` (the generated tests) and `python tools/preflight.py`.
3. Report: the board, the reward score table, files created, what you asked and what was answered,
   what was NOT verified (live model, live sandbox, Modal). Suggest the first real run, without running it:
   `python -m src.run <name> --trials 3 --provider nebius --model <id>`.

## When a check fails
Fix the env code and run the same check again. After 3 failed attempts on one stage, stop and show the
user the failure and your best explanation. Do not move to the next stage while one is `[FAIL]`.

## Resuming
`python -m tools.newenv status <name>` shows the board and the next stage. Continue from there.
Any stage whose files changed after it passed shows `[STALE]`: check it again before going on.
