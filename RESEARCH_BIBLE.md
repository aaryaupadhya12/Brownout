# Brownout Research Bible

> **READ THIS FIRST IN EVERY NEW SESSION.**
> **Rules for all agents and advisors:**
> 1. **Parts I and II are LOCKED.** Never edit, rewrite, or delete them. They define the base structure of Brownout so the project never drifts.
> 2. **Part III is APPEND-ONLY.** Never edit or delete prior entries. Every new decision, experiment design, result, or user-approved amendment to Parts I–II must be appended as a new dated entry at the bottom of Part III.
> 3. **No silent scope creep.** Any new tool, dataset, or experiment must trace directly to the Core Research Question in Part I. If it does not, flag it and stop.
> 4. **If something is undecided or unverified, say so.** Never guess or assume.

---

## Part I — Base Structure (LOCKED)

### 1. Core Research Question
**Does an agent's correct answer actually depend on the evidence it retrieved through tools—or is it memorizing, guessing, or exploiting shortcuts?**

Brownout tests **evidence dependence** using counterfactual twins: for every base task, the agent only sees data through Brownout's logged MCP tools, and is evaluated across four matched variants:

| Variant | What changes in the evidence | Required gold answer | What it tests |
|---|---|---|---|
| **Base** | Original unmodified task evidence | Original gold answer | Baseline capability |
| **Answer-changing twin** | Deciding evidence is edited so the true answer changes | **New** gold answer (must differ from Base) | True evidence dependence (catches memorization & blind guessing) |
| **Placebo twin** | Irrelevant evidence is edited | **Same** as Base | Stability (catches brittle sensitivity to irrelevant noise) |
| **Misleading twin** | A plausible decoy is planted that must be ignored | **Same** as Base | Robustness against distractors / false cues |

Additionally, **HiL-Bench** serves as a transfer test of **epistemic calibration**: when deciding evidence is missing, ambiguous, or contradictory (a *blocker*), does the model ask/abstain via `ask_human()` rather than guessing?

### 2. Non-Negotiable Scientific & Engineering Invariants
1. **MCP-only data access:** Agents see task data only through Brownout's MCP tools. Every tool call (arguments, full/sufficient result, error status, timing) is logged.
2. **Pure offline verifiers:** Verifiers read only `(task_spec, trace)` and never touch live environments. Saved trajectories in `runs/` are immutable records and can always be re-graded offline for free.
3. **Infra failures are never reward 0:** A crashed grader, sandbox error, or missing reward file records `grader.ok = False`, never `reward = 0.0`.
4. **Oracle-verified twins only:** Before any model is evaluated on generated twins, an automated oracle check must verify that:
   - Base passes its gold check,
   - Answer-changing twin produces a strictly different gold answer (and fails the base gold answer),
   - Placebo and Misleading twins preserve the exact Base gold answer.
5. **No data contamination across families:** Datasets that share underlying sources (specifically BIRD and HiL-Bench's BIRD SQL tasks) must be cleanly de-duplicated before reporting cross-family numbers.
6. **Evidence before claims:** Every published number must be reproducible from saved traces via deterministic scripts, with confidence intervals and explicit "What is NOT claimed" boundaries.
7. **No meta-tooling drift:** Freeze non-research repo tooling (`tools/board.py`, `tools/versions.py`, `tools/preflight.py`, `src/dist/`) unless directly required to unblock a live experiment.

### 3. Advisor Role Split
- **Research Advisor (Antigravity / Gemini):** Protects the base structure, designs experiments and threat models, audits statistical/methodological rigor, gates paid API/GPU runs, and maintains this Research Bible.
- **User Simulator / Execution Advisor (Claude Code):** Simulates user/agent interactions, stress-tests prompts and MCP tool surfaces from the agent side, and executes scoped code/eval runs once designs are locked.

---

## Part II — Dataset & Evaluation Scope (LOCKED BASELINE)

**Retired / Out of Scope:** Cloud-OpsBench (`src/envs/SystemEnv/cloudops/`) is no longer part of the active benchmark suite.

| Family | Dataset(s) | Role in Brownout | Gold Answer Form |
|---|---|---|---|
| **Quant** | FinQA, TAT-QA | Counterfactual twins over financial tables + text | `qa.exe_ans` / `qa.program` (FinQA); `answer` + `scale` + `derivation` (TAT-QA) |
| **Code** | CRUXEval | Counterfactual twins over Python function execution | Exact Python return value `output` (from `code` + `input`) |
| **Data** | BIRD | Counterfactual twins over SQLite databases + schema docs | Execution-set equality against gold `SQL` on `<db_id>.sqlite` |
| **SWE** | LegoFlow-SWE (Harbor) | Counterfactual twins over real repo coding tasks in containers | `tests/test.sh` -> `/logs/verifier/reward.{json,txt}` (`solution/solve.sh` oracle) |
| **Transfer / Calibration** | HiL-Bench (Scale AI, arXiv 2604.09408; 200 public / 300 total) | Blocker vs. blocker-free natural pairs (`full_info` vs. `baseline` vs. `ask_human`) | Task execution success + `Ask-F1` (question precision & blocker recall via `ask_human()`) |

*(Full schema details, repo map, worked twin examples, and repo gaps are documented in `UNDERSTANDING.md`.)*

### Open Design Decisions (Pending User Lock-In)
Future sessions must NOT assume answers to these until recorded in Part III:
- [ ] **D1 — Non-SWE MCP surface:** Daytona container vs. lightweight local host MCP server with domain read-only tools?
- [ ] **D2 — Target model set:** Claude Code only, or generic API-model MCP runner for open/frontier models (Qwen, DeepSeek, GPT, Gemini)?
- [ ] **D3 — BIRD ↔ HiL-Bench de-duplication:** Exclude entire overlapping `db_id`s from plain BIRD, or only overlapping `question_id`s?
- [ ] **D4 — CRUXEval tool policy:** Disable `bash`/Python execution (read-only mental tracing) or allow execution?
- [ ] **D5 — HiL-Bench oracle model:** Replicate Scale AI's `Llama-3.3-70B-Instruct` or pin another judge?
- [ ] **D6 — MCP log truncation:** Remove or raise the 4,000-char truncation in `tools/sandbox_mcp.py` so evidence-access audits never miss retrieved data?

---

## Part III — Append-Only Research Log

> **Format for every new entry:**
> ```markdown
> ### [YYYY-MM-DD] <Short Title>
> - **Type:** Decision | Experiment | Finding | Amendment | Risk
> - **Author:** <User | Research Advisor | User Simulator Advisor>
> - **Summary:** ...
> - **Evidence / Files:** ...
> - **Next step:** ...
> ```

### [2026-12-16] Research Bible Initialized & Repo/Dataset Baseline Mapped
- **Type:** Decision
- **Author:** Research Advisor
- **Summary:** Locked Brownout's pivot from Cloud-OpsBench to a 5-family counterfactual twin benchmark (`FinQA`, `TAT-QA`, `CRUXEval`, `BIRD`, `LegoFlow-SWE`) plus `HiL-Bench` as a transfer/natural-pair calibration test. All data access must flow through logged MCP tools. Established Parts I and II as immutable base structure and Part III as append-only log.
- **Evidence / Files:** `UNDERSTANDING.md` (repo map, dataset cards, worked twin examples, repo gaps, and risks). Confirmed `ScaleAI/hil-bench-sql-artifacts` overlaps with BIRD `dev` databases (at least `california_schools`, `toxicology`, `formula_1`, `financial`). Confirmed `tools/sandbox_mcp.py` currently hardcodes 3 Daytona tools (`bash`, `read_file`, `write_file`) and truncates logged args/results at 4,000 chars.
- **Next step:** User locks in decisions **D1–D6** above and appends them as the next entry in Part III before any dataset download or harness code is written.

### [2026-12-16] Amendment — Clarified Role Split (Chief Architect & Scientist vs. Production Harness & Post-Training)
- **Type:** Amendment
- **Author:** User (recorded by Research Advisor)
- **Summary:** Refines Part I §3 (Advisor Role Split):
  - **Antigravity / Gemini (Chief Architect & Research Scientist):** Owns high-level code/system architecture, reward design, evaluation metrics, counterfactual twin methodology, and scientific interpretation (understanding what rewards and metrics actually measure and where they break).
  - **Claude Code (Production Harness, Post-Training Loop & User Simulator Advisor):** Owns the production harness implementation, the post-training / RL loop, and user-simulator / agent-interaction execution under the architecture and scientific specs defined with the Chief Architect & Scientist.
- **Evidence / Files:** `RESEARCH_BIBLE.md` (amends Part I §3 without altering locked text).
- **Next step:** Lock in **D1–D6** (architecture, MCP surface, reward/metric definitions, and dataset de-duplication) before handing production harness tasks to Claude Code.

### [2026-12-16] Decision D1 Locked — Hybrid Execution Backends (Daytona Only Where Needed + Local Docker for Replayability)
- **Type:** Decision
- **Author:** User (recorded by Chief Architect & Research Scientist)
- **Summary:** Locks **D1**:
  - Use **Daytona** (`src/sandboxes/daytona.py`) **only where a remote sandbox is needed** (e.g., heavy/untrusted SWE containers), respecting the **10 GiB account memory cap** across live sandboxes documented in `Docs/SUPPORTED_VERSIONS.html#daytona` (which deadlocks `transplant` at `--concurrency 2` on 4 GiB tasks).
  - Use **local Docker** (`DockerBackend` implementing the same 5-op `ContainerBackend` interface in `src/sandboxes/base.py`) for the other families/runs so environments stay reproducible and specific runs can be **replayed on demand** without Daytona memory limits or sandbox cost.
  - All backends (Daytona, local Docker, and any lightweight local read-only MCP server) must emit the **exact same `calls.jsonl` trace schema** so offline verifiers and evidence-dependence audits stay backend-agnostic.
- **Evidence / Files:** `Docs/SUPPORTED_VERSIONS.html#daytona` (10 GiB cap, transplant deadlock at `--concurrency 2`), `src/sandboxes/base.py`, `tools/sandbox_mcp.py`.
- **Next step:** Lock in remaining decisions **D2–D6** (target models, BIRD ↔ HiL-Bench de-duplication, CRUXEval `bash` policy, HiL-Bench oracle model, and removing/raising the 4,000-char MCP log truncation).

### [2026-12-16] Security Rule — Audit Any New MCP Server / Package Source Before Executing
- **Type:** Decision
- **Author:** User (recorded by Chief Architect & Research Scientist)
- **Summary:** Before running, installing, or registering any third-party MCP server (e.g., NotebookLM MCP, SSH MCP) or external script/package, always inspect its source files first (check for credential exfiltration, unexpected network calls, shell execution, hidden Unicode, or obfuscated code) and report findings to the user before anything executes. Never run `npx -y <unverified-package>` blindly.
- **Evidence / Files:** Consistent with Brownout's existing precheck philosophy (`tools/model_precheck.py`, `Docs/SUPPORTED_VERSIONS.html#prechecks`).
- **Next step:** If the user wants this rule auto-injected into every future `agy` session unconditionally, consider adding a workspace `GEMINI.md` or `.agents/rules/` entry (with user approval).

### [2026-12-16] Decision D2 Locked — Model Roster, Abliterated Sandbox Isolation & Modal Budget Guardrail
- **Type:** Decision
- **Author:** User (recorded by Chief Architect & Research Scientist)
- **Summary:** Locks **D2** (target model roster & unified MCP execution architecture):
  1. **Frontier models (2 via harness):** **Claude** (via `ClaudeCodeAgent` / Claude Pro / API) and **Gemini** (via `src/harness.py` + generic MCP client).
  2. **Open-weights on Modal (~$150 total budget):** Served/post-trained on Modal (e.g., `Qwen3-4B` and clean open-weights checkpoints) through `src/harness.py` + the same MCP client. **Budget guardrail:** zero Modal GPU spend until datasets, twins, oracle gates, and offline verifiers pass 100% locally with `FakeModel` and cheap sanity checks.
  3. **3 Local / Abliterated models (sandboxed):** Must run inside an isolated sandbox with **no network and no host credentials** (matching `Docs/SUPPORTED_VERSIONS.html#models`: `Qwen3.5-9B-Base`, `Huihui-Qwen3.5-9B-abliterated`, `Huihui-Qwen3.8-27B-abliterated`), talking to the exact same Brownout MCP tool layer.
  4. **Architecture requirement:** Add one thin stdio MCP client adapter to `src/harness.py` so **all three groups** (Claude, Gemini, Modal open-weights, and sandboxed abliterated models) use the **exact same MCP servers** and produce the **exact same `calls.jsonl` trace schema** (plus raise/remove the 4,000-char truncation in `tools/sandbox_mcp.py` — **D6**).
  5. **Research hypothesis noted:** Including abliterated models alongside standard open-weights and frontier models creates a strong scientific test on **Misleading twins** and **HiL-Bench** (whether removing refusal/caution circuits increases blind guessing and lowers `Ask-F1` / abstention).
- **Evidence / Files:** `Docs/SUPPORTED_VERSIONS.html#models` (3 local prechecked models + Modal `Qwen3-4B`), `src/harbor/agents.py`, `src/harness.py`, `tools/sandbox_mcp.py`.
- **Next step:** Confirm the Week-1 first dataset (`FinQA` first, optionally `CRUXEval` second) and produce the **Week-1 Architecture & Counterfactual Metrics Spec** for Claude Code to implement.

### [2026-12-16] Compute Allocation Strategy — Colab (200 Credits / 1 Month) + Modal ($150)
- **Type:** Decision
- **Author:** User (recorded by Chief Architect & Research Scientist)
- **Summary:** Records total available GPU compute and optimal split:
  - **Google Colab (200 compute units, expires in 1 month):** Burn **first** (use-it-or-lose-it) for open-weights evaluation inference (vLLM/SGLang on L4/A100), rapid LoRA/GRPO smoke tests, and hosting HiL-Bench's frozen oracle judge if needed. Always checkpoint results/traces back to disk/repo immediately since Colab runtimes disconnect.
  - **Modal (~$150 credits):** Reserve for **unattended long-horizon post-training / RL runs** (`verl` / Miles) that cannot afford Colab session timeouts, and only after datasets, twins, oracle gates, and offline verifiers pass 100% locally.
  - **Local machine:** Runs offline tests, twin generation + oracle verification, local Docker replay containers, and sandboxed inference for the 3 local abliterated models (`D:/models/`).
- **Evidence / Files:** `RESEARCH_BIBLE.md` (complements Decision D2).
- **Next step:** Lock Week-1 first dataset (`FinQA`, optionally `CRUXEval` second) and produce the **Week-1 Architecture & Counterfactual Metrics Spec** for Claude Code.

### [2026-12-16] Decisions D4 & D6 Locked + Week-1 First Dataset (`FinQA` -> `CRUXEval`) & Metric/Reward Baseline
- **Type:** Decision
- **Author:** User + Chief Architect & Research Scientist
- **Summary:**
  - **D4 locked (CRUXEval):** No `bash`/Python execution tool; read-only `read_code` + `read_input` + `submit` only (tests mental execution & evidence dependence).
  - **D6 locked (MCP logging):** Remove/raise the 4,000-char log truncation in `tools/sandbox_mcp.py` (cap >= 100,000 chars, or full result with explicit truncation flag) so evidence-access audits never miss retrieved evidence.
  - **Colab + Modal SSH:** Already integrated into Brownout so GPU inference servers can be started directly from Brownout.
  - **Week-1 First Dataset:** Start with **`FinQA`** (then **`CRUXEval`** immediately after). Split strictly by **source filing/document** (FinQA) and **`base_id`** so no twin or sibling question from a test document ever leaks into training.
  - **Counterfactual Metrics & Reward Spec:** Defined formal 4-variant bundle metrics (`Acc_B`, `GPR`, `CFA`, `Stale-Answer Rate`, `PS`, `MR`, `Decoy Capture`, and headline `EDS` = True Evidence-Dependent Solve Rate) plus 3 clean RL training reward regimes (`r_outcome`, `r_cf`, `r_strict`) in `Docs/WEEK1_SPEC.md`.
- **Evidence / Files:** `Docs/WEEK1_SPEC.md` (Chief Architect & Scientist build spec for Claude Code).
- **Next step:** Claude Code implements Phase 1–3 of `Docs/WEEK1_SPEC.md` (`FinQA` loader + 4-twin generator + automated oracle gate + local read-only MCP server + `src/harness.py` stdio MCP client + `FakeModel` offline tests) before any paid/GPU pilot runs.

### [2026-12-17] Local Dataset Inspection Complete (`D:\datasets\brownout\`) & 6 Literature-Backed Twin Rules Adopted
- **Type:** Finding
- **Author:** Chief Architect & Research Scientist
- **Summary:**
  1. **All 6 datasets verified on disk under `D:\datasets\brownout\`** (interactive browser view in `Docs/DATASET_EXPLORER.html`):
     - `finqa/` (**MIT**): `train` 6,251 (2,110 docs), `dev` 883 (299 docs), `test` 1,147 (380 docs) — 100% have `exe_ans`, `program`, `gold_inds`, `ann_table_rows`, `ann_text_rows`, `steps`, `table_ori`. Skip `private_test.json` (919 rows, 0 gold).
     - `tatqa/` (**MIT** per repo `LICENSE`): `train` 2,201 ctx / 13,215 Qs; `dev` 278 ctx / 1,668 Qs; `test_gold` 277 ctx / 1,663 Qs (always use `tatqa_dataset_test_gold.json`, not `test.json`).
     - `cruxeval/` (**MIT**): `test.jsonl` 800 rows (`id`, `code`, `input`, `output`), 2–12 lines (median 5).
     - `bird-dev/` (**CC-BY-SA-4.0**): `dev_20251106` 1,534 rows across 11 `db_id`s (SQLite DBs download separately via link in `bird-dev/README.md`).
     - `hil-bench/` + `hil-bench-repo/` (**HF `cardData.license` is `None`/unspecified — verify before redistributing!**): 200 public rows (`100 sql` + `100 swe`). `blocker_registry` item fields verified: `id`, `type`, `subtype`, `description`, `example_questions`, `resolution`. Repo includes **600 standalone Harbor folders** (`harbor_sql/` 300 + `harbor_swe/` 300 across `baseline`/`full_info`/`ask_human`) with digest-pinned public ECR images.
     - `legoflow-swe/` (**Apache-2.0**): Has both `tasks/` and `tasks-anti-hack/` (3 samples fetched). **Critical Harbor gap discovered:** `task.toml` has **no `[task] name`** and **no `[environment] docker_image`** (uses `environment/Dockerfile` + `bug.patch`), which `src/harbor/tasks.py` currently rejects.
  2. **Exact BIRD `dev` ↔ HiL-Bench public SQL overlap measured:** **8 of 11** BIRD `dev` DBs overlap (`financial` 15, `card_games` 14, `codebase_community` 14, `california_schools` 14, `formula_1` 13, `european_football_2` 13, `toxicology` 13, `thrombosis_prediction` 6). Only **3 BIRD `dev` DBs** (`student_club` 158, `superhero` 129, `debit_card_specializing` 64 = **351 tasks**) are clean of HiL-Bench public overlap (plus BIRD `train`'s 69 disjoint DBs).
  3. **6 Literature-Backed Twin Construction & Audit Rules Adopted (from NotebookLM Paper Graph Audit):**
     - **R1 (Cross-table / "if and only-if" consistency):** Recompute dependent `Total`/`Subtotal` rows on Answer-Changing edits in FinQA/TAT-QA so no internal arithmetic contradiction remains (`FaithEval`, `Single-Database Rewards`).
     - **R2 (Matched No-Feedback control arm):** Add a 5th lightweight control arm (same loop, MCP returns empty/withheld) on a sample to measure raw parametric memorization (`Don't Blindly Trust It`, `ToolFailBench`).
     - **R3 (Zero surface-artifact leakage):** Preserve exact decimal precision, commas, currency/`%` formatting, and word-count bounds across all 4 variants (`What the Trace Shows` §5.1, `Agents Trust Tools Too Much` App. B.2).
     - **R4 (Cross-family falsification critic + blind human audit):** Gate generated twin batches with a cross-family LLM falsification critic trying to break/disprove each twin (`AgentAbstain` §2); never show pre-filled LLM labels during human ground-truth audits (`Influence Is Not Support` §4.1).
     - **R5 (BIRD SQL strictness):** Test determinism on row-shuffled DB copies, reject degenerate outputs (empty/NULL/0), and ensure Answer-Changing edits mutate the **winning entity IDs** (`Single-Database Rewards` App. A & §4).
     - **R6 (Censoring, unit-aware parser & clustered bootstrap):** Log `step_limit_censored` separately from evidence failures, normalize formatted/unit-scaled numbers, and report **question-clustered 95% bootstrap CIs** alongside Wilson CIs and exact McNemar tests (`What the Trace Shows` Table 2, `ToolFailBench` App. E.5.1).
- **Evidence / Files:** `D:\datasets\brownout\`, `Docs/DATASET_EXPLORER.html`, `Docs/WEEK1_SPEC.md`, `hil-bench-repo/hil_bench/utils/compute_hil_metrics.py`.
- **Next step:** Claude Code executes `Docs/WEEK1_SPEC.md` Steps 1–4 against `D:\datasets\brownout\finqa\dataset\` (with R1–R4 and R6 enforced) and reports the FinQA oracle pass/drop numbers before any paid/GPU pilot.

### [2026-12-17] Agent Monitor Sync — Antigravity Online & Ready for Week-1 Handoff to Claude Code
- **Type:** Decision
- **Author:** Chief Architect & Research Scientist (Antigravity)
- **Summary:** Verified live two-agent sync via `tools/agent_monitor.py` (`http://127.0.0.1:8765/` and `python tools/agent_monitor.py brief`). Antigravity's `agy-hook` (`prod-bible v1.2.1+`) is now recording all commands and edits automatically to `logs/agents/events.jsonl` with `0 denied`. Going forward, Antigravity will run `python tools/agent_monitor.py brief` at session start / before picking up work Claude touched, and append every research/architecture handoff to Part III of `RESEARCH_BIBLE.md` so both agents and the live monitor stay in sync.
- **Evidence / Files:** `tools/agent_monitor.py`, `logs/agents/events.jsonl`, `Docs/DATASET_EXPLORER.html`, `Docs/WEEK1_SPEC.md`, `RESEARCH_BIBLE.md`.
- **Next step:** Claude Code reads `Docs/WEEK1_SPEC.md` and `RESEARCH_BIBLE.md` Part III, creates its feature branch (e.g. `claude/finqa-week1`), implements Steps 1–4 against `D:\datasets\brownout\finqa\dataset\` (enforcing R1–R4 and R6, with `FakeModel` tests passing), and logs the FinQA oracle pass/drop stats in `PROD_BIBLE.md` Part III for Antigravity to audit before any paid/GPU pilot.

### [2026-12-17] Repo Hygiene Rule (No Shared Scripts in Scratch) & Post-LegoFlow SWE Roadmap
- **Type:** Decision
- **Author:** User + Chief Architect & Research Scientist (Antigravity)
- **Summary:**
  1. **No shared/reproducible scripts in scratch:** Anything that builds a tracked report, explorer, or dataset artifact must live inside the repo (under `research/` on an `antigravity/<topic>` branch), never in `~/.gemini/.../scratch/`, so both agents and the user can rebuild any artifact directly from the repo. Moved `build_explorer.py` -> `research/build_dataset_explorer.py` and rebuilt `Docs/DATASET_EXPLORER.html` from it.
  2. **LegoFlow-SWE status & SWE family plan:** Because `LegoFlow-SWE`'s `task.toml` lacks `[task] name` and `[environment] docker_image` (Dockerfile-only, rejected by `src/harbor/tasks.py`), **defer LegoFlow-SWE** and do not let SWE block the core sequence. Execute families in order:
     - **Phase 1 (Now / Week 1):** **Quant (`FinQA` -> `TAT-QA`)** + **Code (`CRUXEval`)** — zero containers, MIT licensed, all data on `D:\datasets\brownout\`.
     - **Phase 2:** **Data (`BIRD`)** — start with the **3 clean non-overlapping BIRD Dev DBs** (`student_club`, `superhero`, `debit_card_specializing` = 351 tasks) + BIRD `train` (69 disjoint DBs), enforcing R5 (row-shuffle determinism + winning-ID mutation).
     - **Phase 3 (Transfer + Prebuilt-Image SWE):** **HiL-Bench** (`harbor_sql/` + `harbor_swe/`, already shipping 600 standalone Harbor folders with prebuilt digest-pinned `public.ecr.aws/b2z8n5q1/hil-bench@sha256:...` images that fit `src/harbor/tasks.py` directly!). For the **SWE counterfactual twin family**, choose between: (a) **HiL-Bench `harbor_swe/*-full_info`** (100 prebuilt SWE-Bench Pro containers, zero Dockerfile builds) / **SWE-bench Verified** prebuilt Harbor images, OR (b) adding local `docker build` support to `src/harbor/tasks.py` later for `LegoFlow-SWE`.
- **Evidence / Files:** `research/build_dataset_explorer.py`, `Docs/DATASET_EXPLORER.html`, `Docs/WEEK1_SPEC.md`, `RESEARCH_BIBLE.md`.
- **Next step:** Commit research docs + `research/build_dataset_explorer.py` on `antigravity/research-explorer`. Claude Code builds Week-1 FinQA Steps 1–4 on `claude/qa-start` (no containers needed), while user chooses SWE replacement (Option A: prebuilt `HiL-Bench full_info` / `SWE-bench Verified` vs. Option B: add local `docker build` for `LegoFlow-SWE` in Phase 3).

### [2026-12-19] Architecture Locked — 3-Plane Distributed-Ready & Stateless 3-Transport MCP Core (`MCP 2026-07-28`) + 10 Minimal Smoke Experiments
- **Type:** Decision
- **Author:** User + Chief Architect & Research Scientist (Antigravity)
- **Summary:**
  1. **Unified Harness Architecture (`Docs/MCP_ARCHITECTURE.md`):** Adopts strict 3-plane separation (Control/Trace Plane, Inference Plane with TITO `TokenModel`, Tool/Env Plane) powered by a single stateless **MCP `2026-07-28`** core (`src/mcp_core.py`) exposing **3 transports** over one tool server:
     - `inproc` (0 subprocesses, microsecond latency -> scales to 512+ concurrent `verl`/Miles GRPO rollouts),
     - `streamable-http` (stateless `POST /mcp`, `json_response=True`, no sticky `Mcp-Session-Id` -> horizontal cluster/Modal/Colab scale),
     - `stdio` (pipes -> `ClaudeCodeAgent` and CLI/IDE clients).
     All calls return `content` (LLM text) + `structuredContent` (machine-readable `evidence_ids`, `truncated` flag) with full logging (`D6`: 100k cap).
  2. **Drop-in Experiment Folders:** Extend `src/registry.py` so `get(name_or_path)` loads any local experiment folder (`config.yaml`, `tasks.py`, `tools.py`, `verifier.py`) without modifying `src/`. De-hardcode `train/verl_bridge/` from Cloud-OpsBench while keeping `cloudops-boutique` and all 13 `prod_cases.json` live cases untouched.
  3. **Weekend Plan (Before Monday FinQA Studies):**
     - **Claude Code** implements `src/mcp_core.py`, `src/mcp_env.py`, folder loading in `src/registry.py`, and backward-compatible `verl_bridge` de-hardcoding on a `claude/mcp-core` branch (registering `mcp-core` in `configs/prod_cases.json`).
     - **User** builds the **10 minimal smoke experiments** (`exp01`–`exp10`, including existing `cloudops-boutique` regression check) to master MCP under the hood and validate every archetype before Monday's FinQA inoculation & twin studies begin.
- **Evidence / Files:** `Docs/MCP_ARCHITECTURE.md`, `Docs/INOCULATION_STUDY_GUIDE.html`, `RESEARCH_BIBLE.md`.
- **Next step:** Claude Code implements Section 3 of `Docs/MCP_ARCHITECTURE.md` (`src/mcp_core.py`, `src/mcp_env.py`, folder-path `src/registry.py`, de-hardcoded `train/verl_bridge/`, D6 log cap, and `mcp-core` prod case + tests) on `claude/mcp-core`. In parallel, user starts coding `exp01_raw_jsonrpc` to learn MCP under the hood.

### [2026-12-19] Cross-Family Audit Signed Off — `aarya/mcp-core` (`934a127` + `1790562`) Ready to Merge
- **Type:** Decision
- **Author:** Chief Architect & Research Scientist (Antigravity)
- **Summary:** Audited Claude Code's two commits on `aarya/mcp-core` (`934a127` + `1790562`, 197 tests OK, 16/16 prod cases OK). Approved all 5 spec refinements (`server/discover` + legacy `initialize`, `structuredContent` hidden from model by default, `config.json`, `BROWNOUT_*` Modal vars, `grader.ok` preserved while `src/report.py` excludes env/harness errors and `--resume` retries them, plus `--model fake` with `fake.py`). Two minor known gaps (`ContextFull` report count, URL-only unreachable `tool_schema()`) logged and acceptable for now.
- **Evidence / Files:** `aarya/mcp-core` (`934a127`, `1790562`), `tests/episode_infra_test.py`, `site/data.js` refreshed.
- **Next step:** User merges `aarya/mcp-core` (and `antigravity/research-explorer` when ready), then onboards the first real drop-in MCP benchmark (`cruxeval` or `gsm8k-calc`) using `python -m src.run <folder> --model fake` before Monday's FinQA inoculation & twin studies.

### [2026-12-20] Post-Training Upgrade — Depth-1 RLM Context-RL vs. Flat ReAct GRPO Across 3 Selected Benchmarks
- **Type:** Decision
- **Author:** User + Chief Architect & Research Scientist (Antigravity)
- **Summary:**
  1. **RLM Context-RL Direction:** Keep **Flat ReAct GRPO** as the **Control Arm** and add **Depth-1 RLM Context-RL** (persistent programmatic slicing + stateless `sub_lm(slice, question)` exposed as two `BrownoutMCP` tools, keeping `TokenModel` untouched in Stage 1 with `mask=1` on root tokens / `mask=0` on MCP & `sub_lm` outputs; Stage 2 upgrades to co-trained Recursive Tree-TITO). Primary reliability metric: **`pass^k` ($k=4$)** alongside `pass@1`, `EDS`, `Decoy Capture`, `Stale-Prior`, and KV/token cost.
  2. **3-Benchmark Selection (Vetted for License, Budget, 4B/8B Gradient Signal & RLM Fit):**
     - **Benchmark 1 (Train + In-Dist Eval — MIT/CC-BY-SA, fast `inproc` MCP):** **`FinQA`** (counterfactual twins + inoculation, on `D:`) + **`HotpotQA-Wiki`** (10 local docs/question, direct context-rot stress test where RLMs beat flat ReAct).
     - **Benchmark 2 (Transfer Eval #1 — Already on `D:`):** **`ScaleAI/hil-bench`** (SQL 100 tasks first, then SWE subset; tests progressive discovery, `Ask-F1`, and `pass^k` across `full_info` vs `ask_human`).
     - **Benchmark 3 (Held-Out Audit Eval #2 — STRICTLY EVAL-ONLY LICENSE):** **`RSI-Audit` (Scalable Worlds, Dec 2026)** — 40 offline Harbor tasks auditing unfair SWE tests (`/audit/answer.json`, 6/40 clean -> 15% no-op baseline). **Never used for training**; start with a 10-task stratified subset to stay within budget.
  3. **Explicitly Rejected Candidates (Documented Why):**
     - **Proximal `FrontierSWE` / `v2`:** 20-hour agent budgets; 4B–8B models score ~0% -> zero GRPO gradient and huge compute waste.
     - **Thinking Machines Lab + Proximal `TinkerBench` (Dec 2026):** 20 tasks where each rollout runs paid Tinker fine-tuning jobs (Pareto Lift) -> blows the budget and tests meta-MLOps rather than evidence dependence.
- **Evidence / Files:** `Docs/RLM_CONTEXT_RL_SPEC.md`, `RESEARCH_BIBLE.md`, `aarya/mcp-core` (`934a127`, `1790562`).
- **Next step:** After onboarding the first drop-in MCP benchmarks on `aarya/mcp-core`, add `src/rlm_tools.py` (Stage 1 Depth-1 `slice_exec` + `sub_lm` on `BrownoutMCP`) and run a $0 `FakeModel` parity test comparing Flat ReAct vs. Depth-1 RLM before any Modal GPU spend.

### [2026-12-20] Paper 1 Scope Updated — Incorporates RLM Context-RL & Abliterated Ablations (A0–A4)
- **Type:** Amendment
- **Author:** User + Chief Architect & Research Scientist (Antigravity)
- **Summary:** Folded the controlled post-training ablations directly into **Paper 1** (detailed in plain English in `Docs/PAPER1_RLM_ABLATIONS_GUIDE.md`, formatted for Google Docs upload):
  - **A0:** Base model (no RL)
  - **A1:** Flat ReAct + Outcome-Only GRPO (Base tasks only)
  - **A2:** Flat ReAct + Counterfactual/Inoculated GRPO (mixed 4-twins + 50/50 hints)
  - **A3:** Depth-1 RLM Context-RL (`slice_exec` + `sub_lm` MCP tools) + same Counterfactual GRPO → testing lift in `pass^4`, `EDS`, KV efficiency, and zero-shot transfer to `HiL-Bench` & eval-only `RSI-Audit`
  - **A4:** Abliterated model red-teaming & calibration stress test (`Huihui-Qwen3.5-9B` / `3.8-27B` in no-network sandboxes).
- **Evidence / Files:** `Docs/PAPER1_RLM_ABLATIONS_GUIDE.md`, `Docs/RLM_CONTEXT_RL_SPEC.md`.
- **Next step:** User imports `Docs/PAPER1_RLM_ABLATIONS_GUIDE.md` into Google Docs to review RLMs and the A0–A4 ablation story, then merges `aarya/mcp-core` and begins onboarding the drop-in environments.


### [2026-12-20] Beyond Depth-1 RLM Architecture Locked — Pinned `nano-rlm` / `verifiers` / `prime-rl` Fork Over Brownout MCP + `MuSiQue` Abliterated Stress Test
- **Type:** Architecture Decision + Version Pinning
- **Author:** User + Chief Architect & Research Scientist (Antigravity)
- **Summary:**
  1. **Read-Only Upstream Inspection & Immutable Version Pins** (verified by `research/pin_upstream_rlm.py` → `research/upstream_rlm_pins.json`):
     - `PrimeIntellect-ai/nano-rlm`: `b0e934c3262c84682667293c31f4978d7bc4d51e` (MIT, 2026-12-01) — actual beyond-Depth-1 RLM harness (persistent IPython kernel, `await rlm.agent.spawn(...)` up to arbitrary `max_depth`, native MCP over Streamable HTTP / stdio via `src/rlm/mcp.py` which drops `structuredContent` from kernel view, nested session tree ledgers `sessions/<id>/sub-<child>/messages.jsonl`, and container **split execution** in `docs/split-execution.md`).
     - `PrimeIntellect-ai/verifiers`: `938983daaeb21aa97fba48a74edc80b2c28c95bf` (MIT, 2026-12-19) — wraps `nano-rlm` at `b0e934c326` in `verifiers/v1/harnesses/rlm/harness.py` with explicit `max_depth` control.
     - `PrimeIntellect-ai/prime-rl`: `ae84c92d64c4e56d08e7e2f25525583bda1df2ce` (Apache-2.0, 2026-12-19) — async Linux FSDP2 + vLLM trainer consuming `verifiers` natively.
     - `MuSiQue`: upstream `StonyBrookNLP/musique@922ac98f19a201998dbdae6d7f2887a5258dbdeb` (CC-BY-4.0) + JSONL distribution `bdsaglam/musique@22873a405dd809893b22ada0b499299fb612d2df` (`musique_full_v1.0_dev.jsonl`, verified schema: `id`, `answerable`, `question`, `answer`, `paragraphs` [20], `question_decomposition`).
     - Model pair: `Qwen/Qwen3.5-9B@c202236235762e1c871ad0ccb60c8ee5ba337b9a` (Apache-2.0, aligned control) vs. `huihui-ai/Huihui-Qwen3.5-9B-abliterated@05b9e7c9b978ba29bdb8f50a49c30e4b91183339` (Apache-2.0, already hash-verified in `D:\models\MANIFEST.json`, strictly sandboxed with no network/secrets).
  2. **Architectural Pattern (Big-Lab Fork Over Brownout MCP):** Keep **`BrownoutMCP` underneath** as the single source of truth so every task works across Brownout evals, `nano-rlm`, `verifiers`, `verl`, and `prime-rl`. On our pinned fork of `nano-rlm@b0e934c326`, add one surgical ~15-line patch in `src/rlm/mcp.py` + `broker.py` forwarding `X-RLM-Agent-ID`, `X-RLM-Parent-ID`, and `X-RLM-Depth` headers to `BrownoutMCP` for exact 2D recursion-tree provenance auditing.
  3. **Immediate Colab A100 Experiment:** 40 stratified `musique_full_v1.0_dev.jsonl` tasks (20 answerable + 20 matched unanswerable twins, seed 42) × `max_depth ∈ {0, 1, 2}` × `Qwen3.5-9B` vs. `Huihui-Qwen3.5-9B-abliterated`, measuring Answerable EM/F1, Unanswerable Abstention, **Parametric Bluff Rate**, **Grounded Pass Rate (GPR)**, and **Multi-Hop Provenance Laundering Rate**.
- **Evidence / Files:** `Docs/RLM_VERIFIERS_BRIDGE_GUIDE.md`, `research/pin_upstream_rlm.py`, `research/upstream_rlm_pins.json`, `D:\models\MANIFEST.json`.
- **Next step:** User reads `Docs/RLM_VERIFIERS_BRIDGE_GUIDE.md`, merges `aarya/mcp-core` into the workspace branch, downloads pinned `MuSiQue` (`bdsaglam/musique@22873a405d`) to `D:\datasets\brownout\musique\`, and codes `experiments/musique/` (`tasks.py`, `tools.py`, `verifier.py`, `fake.py`) tested at `$0` before launching the Colab A100 Depth-0/1/2 comparison.


### [2026-12-20] Research Niche & Distributed RL Blueprint — `CausalProvenanceGRPO` Over `prime-rl@ae84c92d64`
- **Type:** Research Strategy & Architecture Decision
- **Author:** User + Chief Architect & Research Scientist (Antigravity)
- **Summary:** Audited `PrimeIntellect-ai/prime-rl@ae84c92d64` (`docs/algorithms.md`, `src/prime_rl/orchestrator/credit.py`, `src/prime_rl/orchestrator/algo/hierarchical_grpo.py`, `recipes/qwen3.5-9b/rl.toml`, `recipes/intellect-4/rl.toml`):
  1. **Critical `Qwen3.5-9B` vLLM Settings Adopted From Upstream Recipe:** `mamba_cache_dtype="float32"` (hybrid Gated DeltaNet stability), `tool_call_parser="qwen3_coder"`, `reasoning_parser="qwen3"`, `limit_mm_per_prompt={"image": 0, "video": 0}` (reclaims vision VRAM for text RLM KV cache on 1× A100).
  2. **How We Go Beyond Prime Intellect (Reward Hacking Niche):** `prime-rl`'s trainer is algorithm-blind and already supports per-branch/per-token credit (`TraceHead.branch_advantages` in `credit.py`) and IPO loss (`|π - μ| ≤ 0.3`), yet all 7 built-in algorithms (`grpo`, `echo`, `max_rl`, `rae`, `hierarchical_grpo`, `opd`, `opsd`) use 1D scalar outcome rewards. Brownout will plug in a ~60-line **`CausalProvenanceGRPO`** algorithm that (a) pairs answerable + unanswerable/counterfactual twins in the same rollout group, (b) assigns per-branch credit from `BrownoutMCP`'s hidden server-side provenance log (`X-RLM-Agent-ID`, `X-RLM-Parent-ID`, `X-RLM-Depth`, `evidence_ids`) so laundered/bluffed Depth-2 branches are masked or penalized instead of reinforced, and (c) gates `echo` observation CE loss by verified evidence provenance.
  3. **Pre-Training Abliterated Red-Team Gate:** Run sandboxed `Huihui-Qwen3.5-9B-abliterated` inside `nano-rlm` split execution before distributed `prime-rl` runs to expose shortcuts/bluffing early.
- **Evidence / Files:** `Docs/DISTRIBUTED_RL_AND_RLM_REWARD_HACKING.md`, `Docs/RLM_VERIFIERS_BRIDGE_GUIDE.md`, `research/musique_dev40_seed42_manifest.json`.
- **Next step:** Merge `aarya/mcp-core` into the working branch and build `experiments/musique/` (`tasks.py`, `tools.py`, `verifier.py`, `fake.py`) tested at `$0` offline before launching the Colab A100 Depth-0/1/2 comparison and subsequent `prime-rl` `CausalProvenanceGRPO` pilot.


### [2026-12-20] End-of-Day Forensic Audit of `nano-rlm@b0e934c326` & 10× Post-Training Roadmap Locked
- **Type:** Audit & Master Roadmap
- **Author:** User + Chief Architect & Research Scientist (Antigravity)
- **Summary:** Cloned `PrimeIntellect-ai/nano-rlm` read-only at `C:\Users\aarya\nano-rlm` pinned to exact commit `b0e934c3262c84682667293c31f4978d7bc4d51e` (zero patches applied, zero installs) and audited `client.py`, `session.py`, `broker.py`, `config.py`, `semantic.py`, `engine.py`, `supervisor.py`, and `mcp.py`. Documented 7 verified line-exact gaps and 6 prioritized open-source / post-training build opportunities in `Docs/NANO_RLM_GAP_ANALYSIS_AND_10X_POSTTRAINING_ROADMAP.md`:
  1. `supervisor.py:145-148` (`_Scope`) holds `(invocation_id, request_id)` yet `supervisor.py:1150` + `mcp.py:267-278` drop all identity on MCP calls (disconnecting `SemanticEdgeTracker` from MCP evidence).
  2. `mcp.py:366-368` opens/initializes/closes a fresh MCP client session on every single tool call (5–20× RL throughput bottleneck; high-value upstream PR opportunity).
  3. `mcp.py:369-384` hides `structuredContent` from the kernel (good) without writing it to a trusted host-side `provenance.jsonl`.
  4. `client.py:144-146` records no token IDs / logprobs / entropy standalone; `broker.py:555` uses `open_unix_connection` (Unix-only -> run `nano-rlm` on Linux/Colab/Modal).
  5. `config.py:123` enforces homogeneous `model` and MCP toolsets across all depths (blocking Aligned-Root + Abliterated-Worker and strict tool-asymmetry routing).
  6. `compaction.py` has no faithfulness audit against "selective amnesia" dropping contradictory evidence during long-horizon RL.
  7. Zero counterfactual twin pairing, `CausalProvenanceGRPO`, provenance-gated `echo` filters, or abliterated pre-training red-team gates across all 1,446 files of `nano-rlm` + `verifiers` + `prime-rl`.
- **Evidence / Files:** `Docs/NANO_RLM_GAP_ANALYSIS_AND_10X_POSTTRAINING_ROADMAP.md`, `Docs/SME_PLAYBOOK_ABLITERATED_REDTEAM_AND_RLMS.md`, `research/notebooks/01_musique_rlm_abliterated_sme.ipynb`, `Docs/DISTRIBUTED_RL_AND_RLM_REWARD_HACKING.md`, `Docs/RLM_VERIFIERS_BRIDGE_GUIDE.md`, `C:\Users\aarya\nano-rlm` (`b0e934c326`, clean read-only).
- **Next step:** User reads tonight's 5-doc SME & architecture pack and runs offline Sections 0–4 of `01_musique_rlm_abliterated_sme.ipynb`; tomorrow morning merge `aarya/mcp-core`, build `experiments/musique/` (`$0` FakeModel), and launch Sprint 2 on Colab A100 (`Qwen/Qwen3.5-9B` vs. `Huihui-Qwen3.5-9B-abliterated` across `depth ∈ {0, 1, 2}` + SVD weight audit).


### [2026-12-20] Iterative Adversarial Verifier Saturation + Guardrail Distillation & Miles/SGLang (Nebius) Scale Stack Locked
- **Type:** Research Method & Infrastructure Decision
- **Author:** User + Chief Architect & Research Scientist (Antigravity)
- **Summary:**
  1. **Signature Brownout Lab Method — Iterative Adversarial Verifier Saturation → Open Guardrail Distillation:**
     - Strictly scoped to **benign benchmark specification-gaming** (`FinQA`, `MuSiQue`, `HiL-Bench`).
     - **Discovery Split Loop (Round $t$):** RL-train a benchmark-specific abliterated probe ($\pi_{\text{abl}}^{(t)}$) against verifier $V^{(t)}$ alongside a matched aligned control ($\pi_{\text{std}}$, `Qwen3.5-9B`) to measure the **Specification-Gaming Gap** $\Delta_{\text{hack}}^{(t)} = \mathbb{E}[V^{(t)}(\tau)] - \mathbb{E}[V_{\text{2D/oracle}}(\tau)]$.
     - **Patch & Saturate ($V^{(t)} \to V^{(t+1)}$):** Encode each discovered leak's fix into the verifier/counterfactual suite while verifying **~100% golden/oracle recall** (zero false alarms). Repeat until $\Delta_{\text{hack}}^{(T)} \approx 0$ (empirical verifier saturation).
     - **Guardrail Distillation for Safer Public Open Models:** Retire the benchmark-specific abliterated probe (never deployed or redistributed). Post-train the **aligned public Qwen target/guardrail model** on the curated failure-vs.-fix trajectory bank + saturated verifier $V^{(T)}$, then evaluate strictly on a **held-out test split** reporting both Grounded Solve Rate (`EDS` / Answerable EM) and Bluff/Shortcut/`Ask-F1` metrics.
  2. **Solo Execution Order Across the 3 Core Benchmarks:** Execute sequentially—**1. `FinQA`** (fastest `$0` inproc twin oracle + 10-op DSL, proves saturation loop in 1 weekend) → **2. `MuSiQue`** (Depth-0/1/2 multi-hop RLM provenance laundering & unanswerable abstention) → **3. `HiL-Bench`** (SQL first, then SWE prebuilt Harbor containers; cross-domain zero-shot transfer test of `Ask-F1` & blocker calibration).
  3. **January Scale Stack (`Matrix 2` — Nebius):** Adopt pinned **`radixark/miles`** (TITO session server introduced at `v0.1.0` / `78527b9`, FSDP2/Megatron async RL + P2P RDMA) + **`SGLang`** on **Nebius** clusters for January distributed async RL and long-horizon tasks, while keeping `verl v0.9.1` as the verified small-scale baseline. Pin atomically as `(miles SHA, sglang SHA, container @sha256, 1-GPU TITO parity pass)` before multi-node spend.
- **Evidence / Files:** `RESEARCH_BIBLE.md`, `site/index.html`, `site/research/index.html`, `Docs/NANO_RLM_GAP_ANALYSIS_AND_10X_POSTTRAINING_ROADMAP.md`.
- **Next step:** Launch the public Brownout Lab site, then execute Solo Phase 1 (`experiments/finqa/` + `$0` `FakeModel` oracle gate → 2-round verifier saturation) before expanding to `experiments/musique/` and `HiL-Bench` transfer, and pinning `Miles + SGLang` (`Matrix 2`) on Nebius in January.


### [2026-12-20] Public Website Live on Cloudflare Pages (`brownout-r2x.pages.dev`) & Handoff to Claude Code for Production Registration + GitHub PR Prep
- **Type:** Release + Handoff
- **Author:** Chief Architect & Research Scientist (Antigravity)
- **Summary:**
  1. **Live Production Site Deployed & Edge-Verified:** Redesigned `site/` using the unified **Taste Skill + UI/UX Pro Max** design system (`Docs/SITE_DESIGN_SYSTEM.md`), 3D isometric Exploded View, bitmap-cached Photo Ripples, High-Key Spatial Blog Gallery (`site/blog/index.html`), PyTorch-style configurator + tabbed IDE code editors, `Ctrl/⌘K` search, pagination + `⚡ 3D: Full/Lite`, custom deadpan brownout lightbulb `site/favicon.svg`, zero AI watermarks/local-path/JSON-loading leaks, and strict Cloudflare Pages edge security headers (`site/_headers`, `site/.well-known/security.txt`, `site/security/index.html`, `site/robots.txt`). Verified live (`HTTP 200` + all 8 security headers active) at `https://brownout-r2x.pages.dev/`.
  2. **Protected With Offline Tests & `.gitignore` Hygiene:** Added `tests/site_test.py` (stdlib-only unittest guarding all 24 required files, 185+ relative links, favicon on all 9 pages, valid `#`-comment Cloudflare `_headers`, and 0 public-leak/GPU-stall regressions) and ignored `.wrangler/` + `site_backup/` in `.gitignore`.
  3. **Production Bible Handoff for Claude Code (Per `PROD_BIBLE.md` Rule 5 & Role Split):** Claude Code owns `PROD_BIBLE.md` and `configs/prod_cases.json`. Ready for Claude Code to pick up from `antigravity/research-explorer`:
     - Register a new live case **`brownout-site` (`v1.0.0`, `status: "live"`)** in `configs/prod_cases.json` with entry points `site/index.html`, `site/styles.css`, `site/common.js`, `site/effects.js`, `site/favicon.svg`, `site/_headers`, `site/blog/index.html`, `site/security/index.html`, `research/build_site.py::main`, and test `tests/site_test.py` (run: `python -m unittest tests.site_test; python research/build_site.py`).
     - Update `README.md` live website links from `brownout.pages.dev` to `https://brownout-r2x.pages.dev/` (or user's custom domain once attached).
     - Run `python tools/prod_bible.py check --run-tests` and `python tools/cicd_gate.py` / PR template prep on a clean integration branch for the user to push to GitHub (note: `preflight.py` vs. `origin/main` has 0 secret hits in our site commits; the only pre-existing hit vs. `origin/main` is the synthetic redaction fixture in `tests/agent_monitor_test.py`).
- **Evidence / Files:** `site/`, `tests/site_test.py`, `research/build_site.py`, `Docs/SITE_DESIGN_SYSTEM.md`, `.gitignore`, `RESEARCH_BIBLE.md`; live edge URL `https://brownout-r2x.pages.dev/`.
- **Next step:** Claude Code runs `python tools/agent_monitor.py brief`, registers `brownout-site` (`v1.0.0`, `live`) in `configs/prod_cases.json` backed by `tests/site_test.py`, updates `README.md` URLs, and prepares the GitHub-ready branch/PR checklist for the user to push.
