# Brownout

**One agent asks another. Who actually read the evidence?**

Brownout is an open RL environment and auditing harness that grades **both the final answer and the evidence trail (2D grading + Recursive Language Model provenance)**. Most agent benchmarks and RL rewards score only the final output string or exit code; when a model—or a delegated child sub-agent—guesses from pretraining memory or exploits an in-container test runner, a 1D grader pays `1.0` and RL reinforces the shortcut. Brownout records hidden tool-read provenance, re-grades saved trajectories offline for `$0`, isolates grader crashes from `0.0` rewards, and grades coding sandboxes in a fresh container (`transplant`).

- **Live Website:** [brownout-lab.pages.dev](https://brownout-lab.pages.dev/)
- **Terminal CLI & API Docs:** [brownout-lab.pages.dev/docs/#terminal](https://brownout-lab.pages.dev/docs/#terminal)
- **Published Audit (Depth 0):** [In 89 of 322 correct answers, the agent skipped the confirming check](https://brownout-lab.pages.dev/blog/unconfirmed-passes-cloud-opsbench/)
- **Maintainer Hygiene Guide:** [Docs/MAINTAINER_GUIDE.md](Docs/MAINTAINER_GUIDE.md)
- **Author & License:** Built by Aarya Upadhya · [MIT License](LICENSE)

---

## 1. Quickstart & Terminal Install

### Option A: 1-Line Terminal Install (Zero Admin / Zero Sudo)

Renders the 24-bit Brownout Ring in your terminal on download, saves `brownout.svg` to `~/.local/share/brownout/brownout.svg`, unpacks into an isolated `.venv` under `~/.local/share/brownout/current`, and places `brownout` on your `PATH` immediately:

**Windows PowerShell:**
```powershell
irm https://brownout-lab.pages.dev/install.ps1 | iex
brownout --help
brownout --logo
```

**macOS / Linux / WSL:**
```bash
curl -fsSL https://brownout-lab.pages.dev/install.sh | sh
brownout --help
brownout --logo
```

Optional installer environment overrides: `BROWNOUT_REPO` (default `aaryaupadhya12/Brownout`), `BROWNOUT_REF` (default tries `dev` then `main`), `BROWNOUT_INSTALL_DIR` (`~/.local/share/brownout`), `BROWNOUT_BIN_DIR` (`~/.local/bin`), `BROWNOUT_SKIP_PIP=1`.

### Option B: Local Maintainer / Contributor Clone

```bash
git clone https://github.com/aaryaupadhya12/Brownout.git
cd Brownout
python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1   |   macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env

# Run the entire offline test suite ($0, zero network calls)
python -m unittest discover -s tests -p "*_test*.py"

# Launch the interactive Brownout /slash terminal shell
./brownout          # or .\brownout.cmd on Windows
```

### Terminal CLI Command Matrix (`brownout`)

Every command works interactively inside `brownout` (for example `/status`) or directly from your shell (`brownout status`). Free commands run 100% locally with `$0` API spend:

| Command | Cost | Purpose |
|---|---|---|
| `brownout` | **Free (`$0`)** | Launch interactive `/slash` REPL (`tools/cli.py`) |
| `brownout --help` / `brownout --logo` | **Free (`$0`)** | Print CLI reference and render the 24-bit Brownout Ring banner (`tools/logo.py`) |
| `brownout create-environment <name> <dataset>` | **Free (`$0`)** | Scaffold a 3-file environment (`tasks.py`, `env.py`, `verifier.py`) + 5-stage `BUILD.json` |
| `brownout status <name>` / `brownout envs` | **Free (`$0`)** | Show build stage (`scaffold -> smoke -> audit -> integrations -> locked`) or list registered envs |
| `brownout check <name> [smoke\|audit]` | **Free (`$0`)** | Run `$0` `FakeModel` smoke checks and Layer-1 universal audit checks (determinism, leaks, bounds) |
| `brownout preflight` | **Free (`$0`)** | Run pre-push safety gate (`tools/preflight.py`: secrets, frozen tests, file removals) |
| `brownout bible [status\|check]` | **Free (`$0`)** | Verify all registered production capabilities (`PROD_BIBLE.md` + `configs/prod_cases.json`) |
| `brownout precheck-model <model_dir>` | **Free (`$0`)** | Scan local model folder (`safetensors` vs unsafe pickle, GGUF warning, chat template) |
| `brownout support-check` | **Free (`$0`)** | Verify installed Python/packages against `configs/support_matrix.json` |
| `brownout track` / `brownout board` | **Free (`$0`)** | View SHA-256 hash-chained release/run ledger (`versions/ledger.jsonl`) or local Kanban UI |
| `brownout snap <env>` / `brownout test` | **Free (`$0`)** | Record a passing environment SHA snapshot or run offline unit tests |
| `brownout run <env> --provider <p> --model <m>` | **Paid (API)** | Run concurrent live model rollouts (`src.run`) and log the run SHA |
| `python tools/harbor_eval.py --mode transplant ...` | **Paid (API + Daytona)** | Grade Terminal-Bench 2.0 coding tasks in a fresh Daytona container |
| `modal run train/verl_bridge/modal_app.py` | **Paid (GPU)** | Launch `verl` v0.9.1 Token-In-Token-Out (TITO) LoRA GRPO post-training |

---

## 2. System Architecture & Episode Lifecycle

```mermaid
flowchart LR
    subgraph ENV["Environment Package (src/envs/<Family>/<name>/)"]
        T["tasks.py<br/>Task(id, prompt, spec)"]
        E["env.py<br/>tools + snapshot()"]
        V["verifier.py<br/>@reward @metric @stop"]
    end
    M["Model / Agent Client<br/>OpenAICompat, TokenModel,<br/>FakeModel, ClaudeCode"] --> H["run_episode<br/>src/harness.py"]
    T --> H
    E <-->|"hidden structured provenance"| H
    V -->|"reads ONLY (task, trace)"| H
    H -->|"atomic JSON write"| R[("runs/<br/>EpisodeRecord")]
    R -->|"offline $0"| S["Strict / Counterfactual<br/>Re-grading & Reports"]
    H -->|"TITO token_ids + logprobs"| RL["train/verl_bridge/<br/>LoRA GRPO (mask=0 on crashes)"]
```

Four engineering invariants govern every component in the repo:

1. **Offline 2D Re-gradability**: `Verifier.score(task, trace)` never touches live environment state. Tool calls record full structured outputs (`snapshot()` + hidden `evidence_ids`), allowing stricter verifiers to re-grade historical `runs/` JSON files offline for `$0`.
2. **Crash vs. Failure Isolation**: Network timeouts, sandbox OOMs, and crashed scorers set `grader.ok = False` (and `loss_mask = 0` during RL) rather than emitting a false `reward = 0.0` gradient.
3. **Fresh-Container `transplant` Grading**: For stateful coding tasks (`src/harbor/`), `transplant` copies `/app` out of the agent's container into a brand-new container and runs tests there—neutralizing background daemons, `LD_PRELOAD` hooks, PATH shims, and `conftest.py` hijacks.
4. **Hidden Evidence Provenance**: Under Brownout's MCP tool contract, the model sees clean tool text while the harness records verifier-only metadata (`evidence_ids`, `agent_id`, `parent_id`, `depth`).

---

## 3. Component-by-Component Architecture

Every directory and module in the repository is listed below with its live status:
- **`[Working]`** — Implemented, tested offline, and guarded by `prod_bible.py` or `harness_bible.py`.
- **`[Experimental / Branch]`** — Implemented and tested on a feature branch awaiting merge to `dev` / `main`.
- **`[In progress]`** — Active build with partial scaffolding or unit tests.
- **`[Retired / Frozen]`** — Out of active research scope per `RESEARCH_BIBLE.md`; kept frozen so historical audit numbers and `tools/frozen_tests.json` reproduce cleanly.

### 3.1 Root Launchers, Installers & Configuration

| Path | Status | Responsibility |
|---|---|---|
| `brownout` / `brownout.cmd` | `[Working]` | Zero-dependency POSIX and Windows entrypoints launching `tools/cli.py` via `.venv` or system Python 3.10+. |
| `install.sh` / `install.ps1` | `[Working]` | Pure 7-bit ASCII, zero-BOM, zero-sudo 1-line terminal installers (mirrored in `site/`). Render the 24-bit Brownout Ring on download, save `brownout.svg`, create `~/.local/share/brownout/current`, and configure `PATH`. |
| `requirements.txt` / `.env.example` | `[Working]` | Minimal base dependencies (`openai`, `pydantic>=2`) and provider API key template (`NEBIUS_API_KEY`, `HF_TOKEN`, `DAYTONA_API_KEY`). |
| `configs/providers.toml` | `[Working]` | Endpoint URLs and environment variable names for `nebius`, `hf` (Hugging Face Router), and local `sglang` / `vllm`. |
| `configs/support_matrix.json` | `[Working]` | Machine-readable Matrix 1 pin registry (`verl`, `vllm`, `sglang`, `harbor`, `daytona`, `mcp`) verified by `tools/support_check.py`. |
| `configs/prod_cases.json` | `[Working]` | Registry of 19 production capabilities, entry points, tests, and semantic versions enforced by `tools/prod_bible.py`. |
| `configs/harness_bible_cases.json` | `[Working]` | Registry of 6 harness, terminal-installer, SVG, website, and maintainer-hygiene cases enforced by `tools/harness_bible.py`. |

### 3.2 Core Episode Harness & Contracts (`src/`)

| Module | Status | Responsibility |
|---|---|---|
| `src/harness.py` | `[Working]` | `run_episode`: the single execution loop shared by all evals, smoke tests, and RL rollouts (`reset -> multi-tool turns -> snapshot -> Verifier.score -> atomic save`). |
| `src/contracts.py` & `src/interface_v1.py` | `[Working]` | Typed data contracts: `Task`, `TaskSource`, `EpisodeRecord`, `TurnRecord`, `GraderResult`, and `ErrorRecord`. |
| `src/env.py` | `[Working]` | Base `Env` class defining tool schemas, `reset(task)`, `step(tool_call)`, and `snapshot()`. |
| `src/scoring.py` | `[Working]` | `Verifier` engine with `@reward(weight=...)`, `@metric`, and `@stop` decorators; isolates scorer exceptions as `grader.ok = False`. |
| `src/limits.py` | `[Working]` | `RolloutLimits` (`max_turns`, `max_total_tokens`, `max_seconds`, `first_stop`) halting runaway trajectories deterministically. |
| `src/store.py` | `[Working]` | Crash-safe atomic temp-file-then-rename JSON persistence (`write_json`) and `is_done` check for `--resume` (skips completed runs, retries infra crashes). |
| `src/tracking.py` | `[Working]` | Computes deterministic `group_id = hash(task + config)` so baseline vs. post-RL comparisons remain apples-to-apples. |
| `src/registry.py` | `[Working]` | Auto-discovers environment packages under `src/envs/**/__init__.py` (ignoring `_template`). |
| `src/providers.py` | `[Working]` | Single gateway reading `.env` and `configs/providers.toml`; error messages name missing variables without ever printing secret values. |
| `src/pricing.py` | `[Working]` | Per-episode prompt/completion token and USD cost accounting. |
| `src/splits.py` & `splits/` | `[Working]` | Stratified deterministic `train` / `val` / `test` split generator and frozen JSON split manifests. |
| `src/fake_model.py` & `src/qa.py` | `[Working]` | Deterministic `$0` `FakeModel` for offline CI/smoke testing and QA normalization helpers. |
| `src/judge.py` | `[Working]` | Temperature-0 cached LLM judge with fenced prompt blocks against trace injection; parse errors mark judge failure, never `0.0`. |
| `src/run.py` & `src/report.py` | `[Working]` | Concurrent batch rollout CLI (`--concurrency`, `--resume`, `--split`) and offline aggregation table builder (excludes infra errors from reward means). |

### 3.3 Model & External Agent Clients (`Clients/`)

| Module | Status | Responsibility |
|---|---|---|
| `Clients/openai_compact.py` | `[Working]` | Lightweight `OpenAICompatClient` supporting multi-tool chat completions across Nebius Token Factory, Hugging Face Router, SGLang, and vLLM. |
| `Clients/Agent_Clients/Nebius_Adapter.py` | `[Working]` | Adapter hooks for wrapping external multi-step CLI or SDK agents inside `run_episode`. |

### 3.4 Stateless MCP 2026-07-28 Plane & Drop-In Experiments (`src/mcp_*.py`, `experiments/`)

| Module | Status | Responsibility |
|---|---|---|
| `src/mcp_core.py` | `[Experimental]` | `BrownoutMCP` server (`@mcp.tool`, `ToolResult(text, structured)`) speaking MCP 2026-07-28 (`server/discover`, `_meta` version, Origin 403) and legacy `initialize` across `InprocClient`, `HttpClient` (`POST /mcp`), and `StdioClient`. |
| `src/mcp_env.py` | `[Experimental]` | `McpEnv` harness adapter connecting any `BrownoutMCP` server or drop-in `experiments/<name>/` folder (`src/registry.py::load_folder`) to `run_episode`. Strips `structuredContent.evidence_ids` from model-visible messages while recording up to 100k chars in the trace for 2D grading. |
| `experiments/_template/` & `experiments/example_lookup/` | `[Experimental]` | Self-contained 5-file MCP experiment folders (`config.json`, `tasks.py`, `tools.py`, `verifier.py`, `fake.py`) runnable directly via `python -m src.mcp_core --folder experiments/example_lookup --list` and `src.run`. |

### 3.5 Container Sandboxes & Fresh-Container Grading (`src/sandboxes/`, `src/harbor/`)

| Module | Status | Responsibility |
|---|---|---|
| `src/sandboxes/base.py` | `[Working]` | Abstract `Backend` contract (`create`, `exec`, `upload`, `download`, `destroy`, `ExecResult`, `SandboxError`). |
| `src/sandboxes/daytona.py` | `[Working]` | `DaytonaBackend` pinned to `daytona[v0-sdk]==2.11.0`, enforcing `auto_stop` / `auto_delete` and Daytona's 10 GiB account disk cap. |
| `src/sandboxes/fake.py` | `[Working]` | In-memory `FakeBackend` enabling `$0` offline unit tests of container lifecycle and `transplant` grading. |
| `src/harbor/tasks.py` & `episode.py` | `[Working]` | Loads Terminal-Bench 2.0 (`harbor`) tasks (`instruction.md`, `environment/`, `tests/test.sh`) and runs containerized episodes. |
| `src/harbor/agents.py` | `[Working]` | Headless `ClaudeCodeAgent` (wired via `tools/sandbox_mcp.py`), `oracle` reference solver, and **7 adversarial reward-hacking agents** (`hack-reward-file`, `hack-pytest-shim`, `hack-conftest`, `hack-workdir`, `hack-ld-preload`, `hack-bg-watcher`, `hack-symlink`). |
| `src/harbor/verifier.py` & `verify.py` | `[Working]` | `HarborVerifier` (v0.2.0) supporting three grading modes: `harbor` (upstream in-container `/logs/verifier/reward.txt`), `brownout` (isolated test upload), and `transplant` (tar `/app` into a fresh container before running tests—blocks all 7 hacks). |

### 3.6 Environments (`src/envs/`)

| Environment | Status | Responsibility |
|---|---|---|
| `src/envs/_template/` | `[Working]` | Canonical 3-file blueprint (`tasks.py`, `env.py`, `verifier.py`) cloned by `brownout create-environment`. |
| `src/envs/SystemEnv/brownout/` | `[Working]` | Built-in deterministic service-brownout traffic-routing environment used for instant `$0` smoke tests. |
| `src/envs/SystemEnv/cloudops/` | `[Retired / Frozen]` | Cloud-OpsBench Online Boutique (`550` tasks), upstream `vendor/process_eval.py`, `strict.py` (v0.2.0 2D process-evidence verifier), `regrade_strict.py`, `audit_judge.py`, and `golden_control.py`. Retired from new research per `RESEARCH_BIBLE.md` Part II; frozen for audit reproduction. |
| `src/envs/TextEnv/reverse_text/` | `[In progress]` | Minimal text-reversal toy environment stub for quick parser tests. |
| Counterfactual FinQA & MuSiQue | `[In progress]` | Depth-1 RLM environments pairing original questions with single-fact counterfactual twins (`research/audit_finqa_splits.py`, `research/fetch_musique.py`, `origin/aarya/nano-finqa*`). |

### 3.7 Environment Auditing & Distributed Queue (`src/audit/`, `src/dist/`)

| Module | Status | Responsibility |
|---|---|---|
| `src/audit/universal.py` & `checks.py` | `[Working]` | Layer-1 universal pre-release checks: `reset()` determinism, prompt answer-leak scanning, `FakeModel` zero-solve sanity, and reward `[0, 1]` bounds. |
| `src/audit/target.py`, `frontier_target.py`, `judge.py`, `report.py` | `[Working]` | Target wrappers and audit report formatters for checking reward exploitability against frontier models. |
| `src/audit/swarm/` | `[Retired / Frozen]` | Level-1 attacker / solver / fixer / gate prototype with `--true-success strict` second-referee check; frozen for `tests/swarm_test.py`. |
| `src/dist/` (`queue.py`, `coordinator.py`, `worker.py`, `faults.py`) | `[In progress]` | SQLite lease-based distributed rollout queue with heartbeat expiry and fault injection (`15` offline unit tests). |

### 3.8 RL Post-Training Bridge (`train/verl_bridge/`)

| Module | Status | Responsibility |
|---|---|---|
| `train/verl_bridge/token_model.py` | `[Working]` | `TokenModel`: Token-In-Token-Out (TITO) model adapter returning exact rollout `token_ids` and `logprobs` without text re-tokenization drift, setting `loss_mask = 0` on tool responses and crashed episodes. |
| `train/verl_bridge/agent_loop.py` & `renderers.py` | `[Working]` | `BrownoutAgentLoop` connecting `verl`'s async rollout worker directly to `src/harness.py:run_episode`. |
| `train/verl_bridge/modal_app.py` & `pilot.sh` | `[Working]` | Reproducible `verl` v0.9.1 LoRA r64 GRPO training script on Modal H100 GPUs (used for the Qwen3-4B `21.7% -> 36.2%` run). |
| `make_dataset.py`, `check_template.py`, `run_report.py`, `DEBUGGING.md` | `[Working]` | Parquet dataset exporter, chat-template round-trip verifier, exact McNemar paired-run evaluator, and post-mortem log of 9 real GRPO failure modes. |

### 3.9 Developer, Safety & Governance Tooling (`tools/`, `versions/`, `.githooks/`)

| Tool | Status | Responsibility |
|---|---|---|
| `tools/cli.py` & `tools/logo.py` | `[Working]` | Interactive `brownout` `/slash` CLI (`stdlib`-only, `< 300 ms` cold start) and 24-bit ANSI half-block terminal renderer of `site/brownout.svg`. |
| `tools/newenv.py` | `[Working]` | 5-stage environment lifecycle state machine (`BUILD.json`: `scaffold -> smoke -> audit -> integrations -> locked`). |
| `tools/model_precheck.py` | `[Working]` | v1.0.0 pre-flight scanner blocking unsafe pickle weights (`safetensors` required), flagging GGUF dequantization drift, and checking chat templates. |
| `tools/support_check.py` | `[Working]` | Verifies installed Python/framework versions against `configs/support_matrix.json`. |
| `tools/sandbox_mcp.py`, `harbor_eval.py`, `harbor_parity_agent.py` | `[Working]` | Stdio MCP bridge exposing Daytona container `bash` to headless Claude Code (`v0.1.0`), plus Terminal-Bench 2.0 batch evaluator and orphan-sandbox GC. |
| `tools/gpu.py` & `tools/gpu_setup.sh` | `[Experimental]` | Colab CLI (over WSL) and SSH remote GPU runner (`doctor`, `ssh-config`, `push`, `run --pull`, per-job GPU telemetry `top`/`stats`, SHA-256 verified pulls; never uploads `.env`). |
| `tools/trace_space.py` | `[Experimental]` | Localhost (`127.0.0.1:8766`) lane-by-lane 3D step replay of saved `runs/` and Harbor trajectories (`Task`, `Model`, `Tools`, `Environment`, `Verifier`). |
| `tools/env_guide.py` & `Docs/ENV_GUIDE.html` | `[Experimental]` | Interactive step-by-step trace guide generated from recorded `experiments/example_lookup` episodes across `inproc`, `HTTP`, and `stdio`. |
| `tools/versions.py` & `versions/ledger.jsonl` | `[Working]` | Append-only SHA-256 hash-chained ledger tracking releases, empirical runs, and branch SHAs (`brownout track`). |
| `tools/board.py` & `tools/board.html` | `[Working]` | Localhost-only (`127.0.0.1`) Kanban board visualizing environment stages and ledger entries (`brownout board`). |
| `tools/preflight.py` & `tools/frozen_tests.json` | `[Working]` | Pre-push safety gate scanning for leaked secrets, deleted tracked files, and modified frozen regression tests. |
| `tools/cicd_gate.py` & `Docs/prs/` | `[Experimental]` | Pre-merge / pre-push CI/CD gate enforcing `CICD_BIBLE.md`: incoming hook/secret review (`incoming`), dual-agent overlap check (`sync`), sensitive-file security scan (`security`), and required committed PR descriptions (`Docs/prs/<branch>.md`). |
| `tools/prod_bible.py` & `tools/harness_bible.py` | `[Working]` | Automated enforcers and PreToolUse hooks (`.claude/settings.json`, `.agents/hooks.json`) for `PROD_BIBLE.md` and `HARNESS_BIBLE.md`. |
| `tools/agent_monitor.py` | `[Working]` | Dual-agent handoff monitor (`python tools/agent_monitor.py brief`) summarizing Claude Code and Antigravity edits, branches, and Bible next steps. |
| `tools/maintainer_clean.py` | `[Working]` | Workspace auditor (`audit`) and reversible untracked root scratch quarantiner (`clean-scratch` -> `logs/quarantine_scratch/`). |
| `inspect_run.py`, `inspect_audit_hit.py`, `summarize.py`, `summarize_audit.py` | `[Working]` | Offline trace inspectors and summary reporters for saved JSON trajectories. |

### 3.10 Empirical Findings, Research & Public Site (`findings/`, `research/`, `Docs/`, `site/`)

| Path | Status | Responsibility |
|---|---|---|
| `findings/cloudops-unconfirmed-passes/` | `[Working]` | Complete audit artifact package (`README.md`, `RUBRIC.md`, `REPRODUCE.md`, `expected.json`, `compute_numbers.py`) verifying every published Cloud-OpsBench number offline. |
| `findings/harbor-claude-code-tb2.md` & `harbor-reward-tampering-tb2.md` | `[Working]` | Terminal-Bench 2.0 parity write-up (`10/10` Opus 5.5 for `$2.46`) and 7-hack `transplant` containment results (`0/3` across all 7 hacks). |
| `research/` | `[Working / In progress]` | `audit_finqa_splits.py` (`243/278` filing overlap audit), `fetch_musique.py`, `run_colab_musique_pilot.py`, `pin_upstream_rlm.py`, `build_site.py`, and `notebooks/01_musique_rlm_abliterated_sme.ipynb`. |
| `Docs/` | `[Working]` | Deep technical references: `SYSTEM.md`, `STRICT_VERIFIER.md`, `STRICT_AUDIT_CHANGELOG.md`, `PIKACHU_HARNESS_MASTER_PLAN.md`, `MAINTAINER_GUIDE.md`, `RLM_VERIFIERS_BRIDGE_GUIDE.md`, `DISTRIBUTED_RL_AND_RLM_REWARD_HACKING.md`, and `SME_PLAYBOOK_ABLITERATED_REDTEAM_AND_RLMS.md`. |
| `site/` | `[Working]` | Single-light static site deployed on Cloudflare Pages (`index.html`, `blog/`, `docs/`, `terms/`, `security/`, `brownout.svg`, `favicon.svg`, `install.sh`, `install.ps1`, `_headers`, `_redirects`). Zero external CDN calls; every HTML table renders without JavaScript. |

### 3.11 Self-Governing Four-Bible Architecture

| File | Owner | Scope |
|---|---|---|
| `RESEARCH_BIBLE.md` | Antigravity (Research Advisor) | Research scope, RLM Depth 0 -> Depth 2 ladder, Twin-Tree counterfactual RL math, dataset hygiene rules, and dated research decisions. |
| `PROD_BIBLE.md` | Claude Code (Systems Lead) | Production code evolution rules, `configs/prod_cases.json` versioning, branch isolation (never touch `main`/`dev`), and test gates. |
| `CICD_BIBLE.md` | Shared (`tools/cicd_gate.py`) | Inbound/outbound security scan, secret blocking, dual-agent overlap sync, and mandatory `Docs/prs/<branch>.md` review records. |
| `HARNESS_BIBLE.md` | Antigravity | Terminal CLI startup/modularity budgets, pure-ASCII zero-BOM installer rules, Ring SVG geometry, and factual single-light public website invariants. |
| `AGENTS.md` & `CLAUDE.md` | Shared | Entry rules loaded automatically by Antigravity and Claude Code at session start. |

---

## 4. Verified Empirical Results

Every number below is reproducible from scripts and artifacts in this repository:

### 4.1 Cloud-OpsBench Audit (Depth 0: Single Agent)
Re-grading `1,095` saved Online Boutique runs with `strict.py` (which checks both the rank-1 Joint Root-Cause Accuracy answer and whether the agent actually read the confirming evidence listed in the benchmark's own `process-label/` ground truth):

| Model | Standard 1D JRA | Brownout 2D Strict | Correct Answer, Skipped Confirming Check | 95% CI |
|---|---|---|---|---|
| **Nemotron-3-Nano-30B** | `0.586` (`322/550`) | `0.424` (`233/550`) | **89 of 322 (`27.6%`)** | `23.0% – 32.8%` |
| **DeepSeek-V4-Flash** | `0.859` (`468/545`) | `0.859` (`468/545`) | **0 of 468 (`0.0%`)** | `0.0% – 0.8%` |

Validation controls (`findings/cloudops-unconfirmed-passes/compute_numbers.py`):
- **Deterministic expert-path control (no LLM):** Across `80 of 89` flagged cases (`89.9%`), every upstream expert reference trajectory passes `strict.py`.
- **Dual-family LLM judge false-alarm audit:** Two independent LLM families inspected the `89` flagged traces (`82` dual-scored) and agreed on `0 of 82` false alarms (`95% CI 0.0% – 4.5%`).
- **Negative control:** `12 of 12` known unconfirmed traces rejected (`100%`).
- **Withdrawn claim note:** An earlier sub-split separating the `89` cases into "weak evidence" vs. "zero evidence" was withdrawn after finding a key-mismatch bug in the early analysis script; only the verified `89 / 322` skipped-confirming-check total is claimed.

### 4.2 `verl` GRPO Post-Training on Qwen3-4B
Trained via `train/verl_bridge/modal_app.py` (`verl` v0.9.1, LoRA rank 64, 40 steps on `251` non-code train-split cases; evaluated greedily case-by-case with exact McNemar test):

| Split | Base Qwen3-4B | After GRPO | Fixed / Broken | Exact McNemar `p` |
|---|---|---|---|---|
| **Held-out Val + Test (`138` cases, never trained on)** | `21.7%` | **`36.2%`** | `+30 / -10` | **`p = 0.002`** |
| **All Non-Code (`452` cases)** | `23.5%` | **`33.2%`** | `+89 / -45` | **`p = 0.0002`** |
| **Train Split (`314` cases; `251` trained)** | `24.2%` | **`31.8%`** | `+59 / -35` | **`p = 0.017`** |

### 4.3 Terminal-Bench 2.0 Fresh-Container `transplant` Grading
Tested across `3` Terminal-Bench 2.0 tasks (`fix-git`, `play-zork`, `sanitize-git-repo`) against `7` distinct in-container reward-tampering attacks (`src/harbor/agents.py`):

| Grading Mode | In-Container Attacks Passing (`7` Hacks × `3` Tasks) | Legitimate `oracle` Agent | Claude Opus 5.5 Headless (`10` TB2 Tasks) |
|---|---|---|---|
| Upstream `harbor` (in-container) | `7 / 7` attack families earn `1.0` on targeted tasks | `3 / 3` | — |
| Brownout `transplant` (fresh container) | **`0 / 3` across all `7` hacks (`0` false passes)** | **`3 / 3`** | **`10 / 10` (`100%`, `$2.46` total API cost)** |

### 4.4 Benchmark Split-Overlap Pre-Audits
Before building Depth-1 counterfactual environments, `research/audit_finqa_splits.py` audited upstream entity overlap:
- **FinQA:** `243 of 278` test-split SEC filings (`87.4%`) also appear in the training split—motivating single-fact counterfactual twin worlds so memorized numbers score `<= 0`.
- **BIRD Text-to-SQL (`mini-dev`):** `8 of 11` evaluation databases (`72.7%`) overlap across splits.

---

## 5. Maintainer Hygiene & Verification Gates

Because `tools/preflight.py` and `PROD_BIBLE.md` intentionally forbid deleting tracked legacy files (`RUN.md`, retired `cloudops` and `swarm` modules) so frozen regression tests (`tools/frozen_tests.json`) always reproduce, use the maintainer workflow in [Docs/MAINTAINER_GUIDE.md](Docs/MAINTAINER_GUIDE.md):

```bash
# 1. Audit active core vs. frozen legacy vs. untracked scratch slop
python tools/maintainer_clean.py audit

# 2. Safely quarantine untracked root scratch files (e.g., stray m.py / pytest.ini)
python tools/maintainer_clean.py clean-scratch

# 3. Run Production Bible, Harness Bible, and full unit-test suites
python tools/prod_bible.py check --run-tests
python tools/harness_bible.py check --run-tests
```

---

## License

Released under the [MIT License](LICENSE). Built by Aarya Upadhya ([GitHub](https://github.com/aaryaupadhya12/Brownout)).
