# Running Brownout

## Requirements

- Python 3.10 or newer
- The `openai` Python package for the OpenAI-compatible client and its tests

`requirements.txt` is currently only a placeholder, so install `openai` explicitly.
Run these commands from the repository root in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install openai
```

If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`
in that PowerShell window, then activate the environment again.

## Run the tests

With the virtual environment active, run the repository's `unittest` tests:

```powershell
python -m unittest discover -s tests -p "*.py"
```

The test files are in `tests/`; the wildcard includes names such as `client_test.py`
and `reset_tests.py`.

## Live model runs

`raw_call.py` is the intended example entry point for making Nebius API calls:

```powershell
python raw_call.py
```

However, the current script contains a placeholder API key (`fake for now`) and
does not read a key from the environment. Do not put a real key in source control.
The live path also depends on the harness, which currently has unresolved runtime
issues, so a live run is not ready to use as-is. Configure secret handling and fix
the harness before relying on this command.

The harness and test fixtures are under `src/` and `tests/`. The model client
accepts an OpenAI-compatible base URL and model ID; see `Clients/openai_compact.py`
and `raw_call.py` when wiring up a provider.

## Preflight before every push

Once per clone: `python tools/preflight.py --install` (points git at `.githooks/`).
After that, every `git push` first checks the pushed commits in a clean checkout:

- **Areas**: which parts changed (`tools/preflight_areas.json`: cloudops, audit-swarm, modal-training,
  daytona, docs, tests, core). Each area runs only its own tests; `core` or unknown files run everything.
  Add a new area (a sandbox, a Modal app, a new env) by editing that JSON.
- **Removals**: deleted files, removed functions/classes/tests, edits under protected paths
  (`vendor/`, `splits/`, `findings/`).
- **Tasks**: every env's task IDs and specs, base vs head. New tasks are fine; removed or changed ones are flagged.
- **Secrets** and **compile errors** always block.
- **Tests**: only failures not in `tools/preflight_baseline.json` block.
  After fixing known failures: `python tools/preflight.py --update-baseline`.

If a flagged change is intended: `PREFLIGHT_ACK=1 git push` (PowerShell: `$env:PREFLIGHT_ACK=1; git push; Remove-Item Env:PREFLIGHT_ACK`).
Every run is logged by SHA: `logs/preflight/history.log`, with full details in `logs/preflight/<time>_<sha>.json`.
Check without pushing: `python tools/preflight.py` (HEAD vs origin/main).

## The Brownout terminal

Run `.\brownout` (Windows) or `./brownout` (Mac/Linux) from the repo root for a shell with slash
commands, like Claude Code's: `/create-environment <name> <dataset>`, `/status`, `/check`, `/enable`,
`/envs`, `/preflight`, `/test`, `/log`, `/claude`, `/help`. Each also works as a one-off,
e.g. `.\brownout status demo-qa`. `/create-environment` runs preflight, the scaffold, asks which
integrations to add, hands the code writing to Claude Code (or you), then checks every stage.
Add the repo folder to PATH to type just `brownout`.

## Versions: public releases and research

Two tracks in one append-only ledger, `versions/ledger.jsonl` (commit it):

```powershell
.\brownout track                                   # both tracks, and what changed since the last public release
.\brownout research strict-ablation -m "question"  # a research thread; repeat with --status done/dropped/promoted
.\brownout release 0.2.0 -m "what changed"         # public: clean tree, preflight since the last tag, tag v0.2.0
.\brownout dashboard                               # logs/dashboard.html
```

Every entry pins the commit and tree SHA, each env folder's tree SHA, every `version = "..."` and
`PROMPT_VERSION` with its file's blob SHA, dataset commits, and sha256 of `--attach` files. Research records
which public release it was built on. Each line holds the sha256 of the line before, so an edited or
removed entry fails `python -m tools.versions verify` and `tests/versions_test.py`. `track` warns when
a component's code changed but its version string did not.

## New environments: /create-environment

In Claude Code: `/create-environment <name> <dataset-git-url-or-folder>`. Claude builds the env stage by
stage (dataset, tasks, env, reward, then optional Harbor, swarm, sandbox, Modal) and checks each one
by running it through the real harness with scripted runs. It asks before writing the reward, adding a
dependency, touching shared code or spending money. The same steps by hand:

```powershell
python -m tools.newenv new <name> --dataset <url-or-folder>   # scaffold + pin dataset + preflight area
python -m tools.newenv check <name> [stage ...]               # run checks, update the board
python -m tools.newenv status <name>                          # the board: OK / FAIL / STALE per stage
```

State is in `<env folder>/BUILD.json`; every check is logged in `logs/newenv/<name>.log` with the git SHA.
