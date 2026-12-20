# Run Brownout envs, one by one

How an env works, step by step: open `Docs/ENV_GUIDE.html` in a browser (rebuild it with
`python tools/env_guide.py`). This page holds just the commands. Run them from the repo root.

## 0. Once: check the core works

```sh
python -m unittest tests.mcp_core_test tests.episode_infra_test
```

## 1. Make a new env

```sh
cp -r experiments/_template experiments/exp01_raw_jsonrpc        # PowerShell: Copy-Item -Recurse experiments/_template experiments/exp01_raw_jsonrpc
```

Then set `"name"` in its `config.json`. The copy runs as is; change it one file at a time:
`tasks.py` (the problems), `tools.py` (what the agent can call), `verifier.py` (the score), `fake.py` (the $0 moves).

## 2. Run one env

| Step | Command | You should see |
|---|---|---|
| Does it load? | `python -m src.mcp_core --folder experiments/exp01_raw_jsonrpc --list` | its tools, which one ends the episode, its tasks |
| Run it at $0 | `python -m src.run experiments/exp01_raw_jsonrpc --model fake --out runs/exp01` | one block per task, `ended_by: submit` |
| Read the scores | `python -m src.report runs/exp01` | one row per task: reward, metrics, `infra` |
| Replay a run slowly | `python tools/trace_space.py` | the 3D trace viewer; pick the run |
| Look at one trace | `python -c "import json,sys; t=json.load(open(sys.argv[1])); print(t['final_state']['evidence_ids_seen'], t['grader']['signals'])" runs/exp01/<file>.json` | what it read, how it scored |

Without a `fake.py`, `--model fake` only says it has no script, so each episode runs to `--max-turns`.
That's a plumbing check, not a result.

## 3. Same env, other transports

Set `"transport"` in `config.json` to `"http"` or `"stdio"` and run step 2 again. The rewards and
`evidence_ids_seen` must not change; if they do, the tools keep state outside `make_mcp(task)`.

## 4. Serve an env's tools on their own

For Claude Code, an IDE, or `curl`:

```sh
python -m src.mcp_core --folder experiments/exp01_raw_jsonrpc --task-id <task id>              # stdio
python -m src.mcp_core --folder experiments/exp01_raw_jsonrpc --task-id <task id> --http 8770  # http://127.0.0.1:8770/mcp
```

Call it by hand (MCP 2026-07-28 wants the three headers to match the body):

```sh
curl -s http://127.0.0.1:8770/mcp -H "Content-Type: application/json" \
  -H "Mcp-Method: tools/call" -H "Mcp-Name: echo" -H "MCP-Protocol-Version: 2026-07-28" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"echo","arguments":{"text":"hi"},"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28"}}}'
```

## 5. Run every env, one after another

```sh
for d in experiments/exp*/; do n=$(basename "$d"); echo "== $n"; python -m src.mcp_core --folder "$d" --list && python -m src.run "$d" --model fake --out "runs/$n" && python -m src.report "runs/$n"; done
```

```powershell
Get-ChildItem experiments -Directory -Filter "exp*" | ForEach-Object { "== $($_.Name)"; python -m src.mcp_core --folder $_.FullName --list; if ($?) { python -m src.run $_.FullName --model fake --out "runs/$($_.Name)" }; if ($?) { python -m src.report "runs/$($_.Name)" } }
```

## 6. A real model (costs money: ask first)

```sh
python -m src.run experiments/exp01_raw_jsonrpc --provider <section of configs/providers.toml> --model <model id> --out runs/exp01-<model>
```

Keys go in `.env`. Add `--resume` to continue a stopped run: it skips finished episodes and re-runs
the ones where the API or the env failed.

## 7. Train on it (GPU, costs money: ask first)

The verl bridge takes a folder as the env:

```sh
BROWNOUT_ENV=experiments/exp01_raw_jsonrpc BROWNOUT_SPLIT_FILE=splits/exp01.json \
  modal run --detach train/verl_bridge/modal_app.py::train --stage smoke
```

(A split file lists the env and its train/val/test task ids: see `splits/cloudops-boutique.json`.)

## When something breaks

| Symptom | Cause |
|---|---|
| `FileNotFoundError: ... needs tools.py` | a file is missing or misnamed |
| `define exactly one Verifier subclass` | `verifier.py` has 0 or 2+ classes: keep one, or set `VERIFIER = ...` |
| fails before any episode | `make_mcp(None)` crashed: guard `task` with `if task is not None` |
| every episode `ended_by: max_turns` | no tool has `is_terminal=True`, or the fake script never calls it |
| `ended_by: error`, error `where: env` | the tool server died or couldn't be reached; the report counts it under `infra`, not as 0 |
| reward 1 but a metric says it didn't look | that's the shortcut your verifier exists to catch |
