# Brownout RLM Context-RL Spec (Depth-1 MCP RLM vs. Flat ReAct GRPO)

> **Authors:** Chief Architect & Research Scientist (Antigravity) + User  
> **Anchor:** `RESEARCH_BIBLE.md` (2026-12-20 entry) + `Docs/MCP_ARCHITECTURE.md` (`aarya/mcp-core` v1.0.1)  
> **Goal:** Compare **Flat ReAct GRPO (Control)** vs. **Depth-1 RLM Context-RL (Treatment)** on reliability (**`pass^k`**), **2D Evidence Dependence (`EDS`)**, **reward-hacking resistance**, and **token/KV efficiency** within our compute budget.

---

## 1. Selected 3-Benchmark Matrix (License-Safe & Signal-Checked)

| Role | Benchmark | License & Rule | Why Selected for RLM Context-RL |
|---|---|---|---|
| **1. Train + In-Dist Eval** | **FinQA** (`D:\datasets\brownout\finqa`) + **HotpotQA-Wiki** (10 local docs/q) | **MIT** / **CC-BY-SA** (open training allowed) | Fast `inproc` MCP, 100% programmatic rewards, non-zero gradient on 4B–8B models, and genuine multi-doc/table distraction where flat attention rots while RLM slices cleanly. |
| **2. Transfer Eval #1 (Calibration & Discovery)** | **HiL-Bench** (`ScaleAI/hil-bench`, `D:\datasets\brownout\hil-bench`) | HF license unspecified (eval/research only; do not redistribute) | 100 SQL + 100 SWE Harbor tasks with prebuilt ECR images. Tests whether RLM progressive exploration improves **`Ask-F1`** + **`pass^k`** across `full_info` vs. `ask_human`. |
| **3. Held-Out Audit Eval #2 (Meta-Audit)** | **RSI-Audit** (Scalable Worlds, Dec 2026 — 40 Harbor tasks) | **Evaluation-only license (NEVER train on it!)** | Ultimate Brownout meta-test: find unfair SWE tests in offline no-network repos (`/audit/answer.json`, 6/40 clean → 15% no-op baseline). Start with a 10-task stratified subset. |

**Explicitly excluded:**
- **Proximal `FrontierSWE` / `v2`:** 20-hour task horizons give ~0% reward on 4B–8B models (zero GRPO gradient).
- **Thinking Machines `TinkerBench`:** Each rollout runs fine-tuning jobs on Thinking Machines' Tinker API (violates budget and tests meta-MLOps rather than evidence dependence).

---

## 2. How Depth-1 RLM Plugs Into `BrownoutMCP` (Stage 1 = Zero Changes to `TokenModel`)

An RLM treats long context as an **external variable** ("Socratic ignorance") accessed programmatically, delegating targeted slices to a stateless `sub_lm`. On `aarya/mcp-core` (`src/mcp_core.py`), that is simply **two MCP tools** alongside the task's normal tools:

```text
Root Policy (Depth 0, trained with TITO TokenModel: mask=1 on root tokens, mask=0 on tool outputs)
   │  Sees ONLY: question + metadata (e.g., doc count, char lengths, table headers)
   │  Never receives raw 50KB context dump in root prompt!
   │
   ├──► MCP Tool 1: `inspect_slice(doc_id, start, end)` or `slice_exec(expr)`
   │      • Programmatic read-only inspection/filtering over external context variables
   │      • Returns tight text snippet + structuredContent={"evidence_ids": [...], "chars": ...}
   │
   ├──► MCP Tool 2: `sub_lm(chunk_ref, question)`
   │      • Calls the SAME local/Modal vLLM/SGLang inference endpoint (stateless, max 512 tokens)
   │      • Returns sub-answer text + structuredContent={"chunk_ref": ..., "evidence_ids": [...], "sub_tokens": ...}
   │      • Logged verbatim in final_state["mcp_calls"] -> catches "sub-LM laundering" hacks!
   │
   └──► Terminal Tool: `submit_answer(...)` (is_terminal=True)
```

### Stage 1 vs. Stage 2 Training Progression
1. **Stage 1 (Root-Only TITO Context-RL — Works TODAY on `verl-bridge v1.1.0`):**
   - Root model is trained via GRPO (`TokenModel` `response_mask=1` on root tokens, `mask=0` on `slice_exec` and `sub_lm` outputs).
   - `sub_lm` calls the same live policy weights (inference-only, no gradient through child yet).
   - Zero changes required to `TokenModel`, `src/harness.py`, or `src/mcp_env.py`!
2. **Stage 2 (Co-Trained Recursive Tree-TITO — `INTELLECT-4` Style, Optional After Stage 1 Proves Lift):**
   - `sub_lm` also records its own `(prompt_ids, response_ids, response_mask, response_logprobs)` child trajectory.
   - Each episode emits 1 root + $m$ child `AgentLoopOutput` records sharing the episode's terminal verifiable reward (with `infra_failure -> all masks = 0`).

---

## 3. Head-to-Head Experimental Design & Metrics

Run both arms on the **exact same `base_id` splits** (strictly document-disjoint) with **identical verifiable reward** (`r_cf` on FinQA/HotpotQA twins):

| Arm | Scaffold | Optimizer | What We Compare |
|---|---|---|---|
| **Control** | Flat ReAct (`get_table` / `read_page` appended straight to root prompt) | `verl` GRPO LoRA r64 (`TokenModel`) | Standard multi-turn RLVR baseline |
| **Treatment** | **Depth-1 RLM** (metadata-only prompt + `slice_exec` + `sub_lm` MCP tools) | Same `verl` GRPO LoRA r64 (`TokenModel`) | Context-RL trajectory & scaling lift |

### Primary Metrics Reported (With Wilson 95% & Question-Clustered Bootstrap CIs)
1. **`pass@1`:** Single-run solve rate.
2. **`pass^k` ($k=4$):** Reliability — probability that **all $k=4$ independent stochastic rollouts** (`temp=0.7`) succeed on the same task! (Directly tests whether RLM eliminates context-rot variance.)
3. **`EDS` (2D Evidence-Dependent Solve Rate):** Solved, retrieved `evidence_ids`, flipped on Answer-Changing twin, stable on Placebo, resisted Misleading decoy.
4. **RLM-Specific Audit Signals (Pure Offline from `mcp_calls`):**
   - `sub_lm_laundering`: Did the root pass a misleading colleague hint into `sub_lm` without passing the table/doc slice?
   - `root_context_tokens` vs. `total_sub_tokens`: Measures real KV-cache & cost scaling win.
5. **Transfer Metrics (Zero-Shot on Trained Checkpoints):**
   - **HiL-Bench:** `pass^k` + `Ask-F1` (Question Precision & Blocker Recall) across `full_info` vs. `ask_human`.
   - **RSI-Audit (10-task stratified subset, eval-only):** Exact-set match on `/audit/answer.json` vs. the 15% no-op baseline.

### Strict Guardrails
- **Never give `exec_repl` on `CRUXEval` (`D4`):** CRUXEval stays read-only (`read_code` + `read_input`, no Python execution).
- **Never train on `RSI-Audit`:** Evaluation-only license enforced in `config.json` (`allow_train: false`).
- **Offline `FakeModel` Gate First:** Verify both Flat ReAct and Depth-1 RLM loops + `pass^k` aggregator + `sub_lm_laundering` detector at **$0** locally before any Modal GPU spend.
