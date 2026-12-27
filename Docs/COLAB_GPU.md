# Colab GPU for Brownout: setup, commands, telemetry, rules

`brownout gpu` (`tools/gpu.py`, production case `gpu-ssh-adapter`) runs Brownout jobs on a rented Colab GPU
(A100 by default) over SSH. Your PC is the source of truth. The Colab runtime is disposable: it gets only the
code a job needs, runs jobs detached, and every result comes back to `runs/gpu/` with sha256 checks.

```
Windows ssh ──ProxyCommand──▶ WSL Ubuntu: colab ssh --proxy-mode ──WebSocket (your Google login)──▶ Colab runtime
     ▲                                                                                              │
     └──── brownout gpu push / run / logs / top / stats / pull (one connection at a time) ◀─────────┘
```

Google's Colab CLI only runs on Linux and macOS, so on Windows it runs inside WSL. Everything else
(`brownout gpu`, `ssh`, your key) stays on Windows.

## 1. One-time setup (about 30 minutes; you do these)

1. **WSL.** In an admin PowerShell: `wsl --install -d Ubuntu`, reboot, and create the Ubuntu user it asks for.
2. **Colab CLI.** In Ubuntu (`wsl -d Ubuntu`):
   ```
   curl -LsSf https://astral.sh/uv/install.sh | sh     # uv, then open a new Ubuntu shell
   uv tool install google-colab-cli
   colab login                                          # browser sign-in with your Google account
   colab version
   ```
   Use a CLI version released on or after 2026-12-04. Earlier ones get HTTP 403 on `colab ssh`
   (googlecolab/google-colab-cli#320). Update with `uv tool upgrade google-colab-cli`.
3. **A key only for Colab.** In PowerShell:
   `ssh-keygen -t ed25519 -f $HOME\.ssh\colab_brownout`
   Colab rejects RSA keys. With a passphrase (recommended), load it into the agent, because jobs can't answer a
   prompt. In an admin PowerShell, once:
   `Get-Service ssh-agent | Set-Service -StartupType Automatic; Start-Service ssh-agent`. Then `ssh-add $HOME\.ssh\colab_brownout`.
4. **ssh config.** `brownout gpu ssh-config` prints the block. Paste it into `C:\Users\<you>\.ssh\config`. It finds
   `colab` inside WSL; if it prints a placeholder, finish step 2 first.
5. **Point Brownout at it.** `brownout gpu use colab-a100 --gpu A100`
6. **Check.** `brownout gpu doctor` should report 0 problems.

## 2. A session

```
wsl -d Ubuntu -- colab new -s brownout --gpu A100     # you start the runtime (costs compute units)
brownout gpu colab sessions                           # is it up?
brownout gpu check                                    # GPU, Python, torch, disk; which commit and adapter it has
brownout gpu push                                     # send the code jobs need
brownout gpu setup                                    # once per runtime (add `verl` for training)
brownout gpu run --pull runs/smoke -- python -m src.run experiments/example_lookup --model fake --out runs/smoke
brownout gpu stats <job>                              # what the GPU did during the job
wsl -d Ubuntu -- colab stop -s brownout               # you stop it; a running runtime keeps billing
```

`run` follows the log. When the job ends, it prints a telemetry summary and pulls `--pull` into `runs/gpu/<name>/`.
Ctrl+C stops following, not the job. Pick it up later with `brownout gpu logs <job> -f`.

## 3. Commands

| Command | What it does |
|---|---|
| `doctor` | Checks WSL, the Colab CLI, the key type, `~/.ssh/config` (via `ssh -G`, no connection), the ssh-agent, the target and running runtimes. Exit 3 if anything is missing. |
| `ssh-config [--host] [--session] [--key]` | Prints the `~/.ssh/config` block for a Colab runtime. |
| `use <alias> [--gpu A100] [--dir]` | Picks the ssh alias and remote folder (saved in `logs/gpu/target.json`). |
| `colab sessions\|status\|usage\|version` | Read-only Colab CLI: runtimes, BUSY/IDLE, compute-unit balance and burn rate. `new`/`stop` are refused here; you run them yourself. |
| `version` (or `--version`) | Adapter and Colab CLI versions. |
| `check [--want H100]` | GPU, Python, torch, disk, RAM, setup state, and the commit and adapter version the box has. Exit 3 on a wrong or missing GPU. |
| `push [--with path]` | Sends `src/ train/ tools/ configs/ experiments/ tests/ Clients/ splits/ requirements.txt LICENSE`. Never secrets, docs, research, site or bibles. `--with` sends one more path explicitly. |
| `setup [verl]` | Runs `tools/gpu_setup.sh` on the box as a job. |
| `run [--name] [--env K=V] [--sample N] [--pull PATH --as NAME] [--no-follow] -- CMD` | Starts a detached job with telemetry every N s (default 5, `0` = off), follows it, then summarizes and pulls. |
| `jobs`, `logs <job> [-f] [-n]`, `kill <job>` | Job states, logs, and a TERM signal to the whole process group. |
| `pull <path> [--as name]` | Copies into `runs/gpu/<name>/` (never over an existing folder), then checks every file against the box's `sha256sum`. Exit 4 if any differ. Logged in `logs/gpu/pulls.jsonl`. |
| `top [--watch N]` | Live view: GPU busy %, memory, temperature, power, P-state, GPU processes, host load/RAM/disk, running jobs. `--watch` refreshes over one connection. |
| `stats <job> [--local] [--json]` | Copies the job's telemetry to `logs/gpu/telemetry/` and summarizes it, with warnings. |
| `shell` | Interactive shell in the repo folder on the box. |

## 4. Telemetry

Every job writes two CSV files on the box while it runs. `run` and `stats` copy them to `logs/gpu/telemetry/`.
- **`<job>.gpu.csv`** comes from `nvidia-smi --query-gpu=... -l N`, with fields `timestamp, index, name,
  utilization.gpu, utilization.memory, memory.used, memory.total, temperature.gpu, power.draw, power.limit,
  clocks.sm, clocks.max.sm, pstate` and `clocks_event_reasons.active` (or the older
  `clocks_throttle_reasons.active`).
- **`<job>.host.csv`** samples `/proc` every N s: `epoch, load1, mem_avail_kib, mem_total_kib, disk_avail_kib`.

Both start with `# brownout-gpu <adapter version> every=<s> fields=...`, so old files stay readable.

`stats` warns in plain words when:
- the GPU was under 10% busy for half the job (waiting on CPU, disk or downloads, not training);
- memory reached 95% or more (close to out-of-memory);
- the GPU hit 85 °C;
- the GPU slowed itself down (power cap, thermal, hardware slowdown);
- host RAM reached 90%;
- the disk had under 5 GiB free.

The Colab CLI itself has no machine-readable telemetry. `brownout gpu colab usage` shows the compute-unit
balance and burn rate as text.

## 5. Rules (Brownout's GPU protocol)

1. **You start and stop runtimes** (`colab new` / `colab stop`). They spend compute units. Agents never run them,
   and `brownout gpu colab` refuses them. Agents run `brownout gpu` jobs only when you ask (CLAUDE.md: no paid or
   GPU runs without asking).
2. **No secrets on the box.** `push` never sends `.env` files or keys. Jobs get only the `--env` values you give
   (secret-looking ones are masked in `logs/gpu/jobs.jsonl`). W&B runs offline, and Hugging Face tokens are
   needed only for gated models.
3. **Closed source.** Only the folders jobs need leave this PC. Docs, research, site and bibles never do,
   unless you send one with `--with`.
4. **No Drive.** Don't mount Google Drive on the runtime. Results come back with `pull`.
5. **Results are records.** `pull` never overwrites a folder in `runs/gpu/`, and checks every file. If the check
   fails, pull again under a new name once the job is done.
6. **Every job is traceable.** `logs/gpu/jobs.jsonl` records the commit, dirty flag, adapter version, telemetry
   interval, masked env and command; `pulls.jsonl` records what came back and whether it verified.
7. **Stop the runtime when you're done.** A forgotten runtime keeps billing.

## 6. Security notes

- **Host keys.** `StrictHostKeyChecking no` and `UserKnownHostsFile /dev/null` apply to the Colab alias only.
  Every runtime is a new machine with a new host key, so there is nothing to pin. The connection runs inside
  Google's authenticated WebSocket, opened with your `colab login`.
- **Your Google login** lives in WSL (the Colab CLI's keyring or config). Its scopes include `cloud-platform`
  and `drive.file`. Run `colab logout` in WSL if you stop using this.
- **The key** is used only for Colab (`IdentitiesOnly yes`), and is ed25519 with a passphrase if possible.

## 7. Troubleshooting

| Symptom | Cause, fix |
|---|---|
| `ssh could not connect (exit 255)` | No runtime (`brownout gpu colab sessions`), wrong session name in `ssh-config`, or another ssh window holds the connection. |
| HTTP 429 `N of N SSH sessions in use` | Colab limits connections per runtime. Close other ssh windows or `top --watch`. |
| HTTP 403 | Colab CLI older than 2026-12-04: `uv tool upgrade google-colab-cli`. |
| Permission denied (publickey) | Key not loaded (`ssh-add`), RSA key, or `-i` in the ProxyCommand points at a different `.pub`. |
| `jobs` says `gone (runtime restarted?)` | The runtime was recycled. Not verified yet: whether Colab reclaims a runtime that runs only background jobs. Check `colab status` during long jobs. |
| `pull` exit 4 | Files changed while copying. Pull again under another `--as` once the job has finished. |

## 8. Versions

The adapter's version is `VERSION` in `tools/gpu.py` and the `gpu-ssh-adapter` case version in
`configs/prod_cases.json`. They change together, with a changelog entry and a `PROD_BIBLE.md` Part III entry
(PROD_BIBLE rules). It is stamped on every push (`.brownout_push.json`), job record and telemetry file, and
`check` warns when the box was pushed by a different version.

- 1.0.0: push, check, setup, run, jobs, logs, kill, pull, shell over one ssh connection.
- 1.1.0: Colab CLI through WSL (`doctor`, `ssh-config`, read-only `colab`), push only job code, telemetry
  (`top`, `stats`, per-job CSVs), sha256-verified `pull`, `run --pull`, version stamps.
