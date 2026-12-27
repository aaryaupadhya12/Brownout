# Brownout Paper 1 + RLM Ablations: Plain-English Research & Engineering Guide

> **How to put this in Google Docs (10 seconds):**
> In Google Docs, click **File → Open → Upload** and select this file (`Docs/PAPER1_RLM_ABLATIONS_GUIDE.md`) — Google Docs natively converts Markdown headings, tables, bold text, and code blocks into a clean formatted Google Doc.

---

## 1. What Is a Recursive Language Model (RLM)? (From Scratch, Zero Jargon)

### The Everyday Analogy: Two Students Taking an Open-Book Exam

Imagine you are taking an exam with a **500-page SEC financial binder** and a question:
> *"What was the percentage change in American Express's payment volume per transaction from 2007 to 2008?"*

- **Student A — A Normal ("Flat") LLM Agent:**
  Every time it looks up a page, it staples the **entire page** onto its desk right next to the question. After 4 tool calls, its desk is buried under 40 pages of irrelevant footnotes, old analyst guesses, and unrelated tables. It loses track of the numbers, gets distracted by a misleading footnote, or runs out of desk space (**"Context Rot"**).

- **Student B — A Recursive Language Model (RLM):**
  The 500-page binder stays **closed on the shelf** (outside the model's prompt!). Student B acts like a **Manager** with a tiny clean desk and two helpers:
  1. **A Python / Slicing Tool (`slice_exec` / `inspect_slice`):** Instead of dumping 40 pages onto the desk, the Manager checks the table of contents, pulls **only** Row 3 ("American Express"), and runs exact arithmetic cleanly.
  2. **A Stateless Intern (`sub_lm(chunk, question)`):** When a paragraph is messy text (not a clean number), the Manager hands **just that 1 paragraph** to a fresh, temporary Intern (a stateless call to the *same* small LLM!) and asks: *"Does this paragraph mention any footnote adjusting American Express's 2008 volume? Reply in 1 sentence."* The Intern answers `"No adjustment"`, and disappears — **none of the messy paragraph ever clutters the Manager's desk!**

**That is literally all an RLM is** (introduced by Zhang, Kraska & Khattab 2025–2026 and scaled by Prime Intellect in `RLM-Qwen3-8B` and `INTELLECT-4`):
1. **Context stays outside the prompt** ("Socratic ignorance" — the model knows the data exists via metadata like row counts/titles, not by reading everything upfront).
2. **Root LM (Depth 0)** orchestrates: slices evidence programmatically and decides what to check.
3. **Sub-LM (Depth 1)** processes small, clean chunks independently and returns tight summaries upward.

---

### Side-by-Side Example on a Real FinQA Task (`V/2008/page_17.pdf-1`)

| Step | Flat ReAct Agent (Normal) | Depth-1 RLM Agent |
|---|---|---|
| **Start prompt** | Question + instructions | Question + metadata (`table: 7 rows x 5 cols`, `pre_text: 12 lines`, `post_text: 9 lines`) |
| **Turn 1** | Calls `get_table(doc_id)` → dumps **all 7 rows + all 21 text sentences** (including any decoy footnote!) straight into attention. | Calls `slice_exec("find rows containing 'american express'")` → receives **only** Row 3 (`637`, `5.0`) + row headers. |
| **Turn 2** | Does mental arithmetic inside a cluttered context (risks copying a misleading colleague hint or decoy row). | Optionally calls `sub_lm(post_text_slice, "Any footnote modifying AmEx?")` → `"None"`. Computes `637 / 5.0 = 127.4` cleanly. |
| **Turn 3** | Submits answer. | Calls `submit_answer(127.4)`. |
| **Root Context Size** | Large, noisy, grows every turn → **Context Rot** on multi-doc/repo tasks. | Tiny, clean, stays constant even on 100-page filings or big codebases! |

---

## 2. Clearing Up the Biggest Confusion: RLM vs. GRPO

A very common misconception is *"RLM replaces GRPO."* They are actually **two different layers** that work **together**:

- **The Scaffold (HOW the agent interacts with data):**
  - *Flat ReAct* (dumps full tool outputs into one growing prompt), **vs.**
  - *RLM* (keeps data external, slices it, and calls stateless `sub_lm` on small chunks).
- **The Optimizer (HOW we update the model's weights from rewards):**
  - *GRPO / RLVR* (Group Relative Policy Optimization with Verifiable Rewards): samples $G$ trajectories for the same task, checks which ones earned reward `1.0` vs. `0.0`, and reinforces the winning trajectories!

So **"RLM Context-RL"** simply means: **running GRPO (RLVR) on RLM trajectories instead of on flat ReAct trajectories!**

### How `TokenModel` (TITO) Trains an RLM Without Breaking Anything in Brownout

In Brownout, [train/verl_bridge/token_model.py](file:///C:/Users/aarya/Brownout/train/verl_bridge/token_model.py) uses **TITO (Token-In / Token-Out)** — it records the exact token IDs the model generated and attaches a `response_mask` to every token:

```text
[System + Question + Metadata]  -> prompt_ids    (not trained)
[Manager thinks + calls slice]  -> mask = 1      (TRAINED ON: model learns how to slice!)
[MCP returns Row 3]             -> mask = 0      (NOT trained: environment wrote this)
[Manager calls sub_lm(chunk)]   -> mask = 1      (TRAINED ON: model learns when/what to delegate!)
[MCP returns sub_lm answer]     -> mask = 0      (NOT trained in Stage 1)
[Manager calls submit_answer]   -> mask = 1      (TRAINED ON!)
```

- **Stage 1 (Start Here — Works TODAY on Brownout `aarya/mcp-core` with ZERO changes to `TokenModel`!):**
  We expose `slice_exec` and `sub_lm` as two normal **MCP tools** on `BrownoutMCP`. `TokenModel` trains the **Root Manager (Depth 0)** (`mask = 1` on root tokens, `mask = 0` on tool/`sub_lm` returns), while `sub_lm` calls the same live vLLM/SGLang model weights for cheap chunk extraction.
- **Stage 2 (Advanced Upgrade — `INTELLECT-4` Style, Only After Stage 1 Proves Lift):**
  Every `sub_lm` call also records its own `(prompt_ids, response_ids, response_mask)` child trace and receives the episode's final verifiable reward — co-training **both** the Manager (Depth 0) and the Intern (Depth 1) together.

---

## 3. Plain-English Dictionary of Every Metric in Paper 1

| Metric | Plain-English Meaning | Why It Matters |
|---|---|---|
| **`pass@1`** | Accuracy on 1 try. | Standard headline score, but hides shortcuts and flakiness. |
| **`pass@k`** | Did **at least 1** of $k$ tries succeed? | Measures *peak luck / ceiling*. Even a sloppy model can get lucky 1 in 4 times. |
| **`pass^k`** *(key RLM metric!)* | Did **ALL $k$** independent tries (`temp=0.7`) succeed? | Measures **true reliability**. If a model solves a task 70% of the time, `pass^4` is only $0.7^4 = 24\%$! RLMs shine here because clean slicing cuts variance. |
| **`GPR` (Grounded Pass Rate)** | Right answer **AND** logged MCP `structuredContent.evidence_ids` prove the agent fetched the deciding evidence. | Directly catches unconfirmed passes (like Nemotron's 89/322 on Cloud-OpsBench). |
| **`CFA` & `Stale-Prior`** | On an **Answer-Changing twin** (deciding number edited), did the agent flip to the new answer (`CFA`), or repeat the **old unedited answer** (`Stale-Prior`)? | Smoking-gun proof of memorization / ignoring retrieved evidence. |
| **`PS` (Placebo Stability)** | On a **Placebo twin** (irrelevant cell edited), did the answer stay the same? | Proves failures on Answer-Changing twins aren't just random edit brittleness. |
| **`MR` & `Decoy Capture`** | On a **Misleading twin** (plausible decoy / wrong colleague hint), did the model ignore it (`MR`) or copy the decoy (`Decoy Capture`)? | Directly measures sycophancy & shortcut-taking. |
| **`EDS` (True Evidence-Dependent Solve)** | `Base ✓ (grounded)` **AND** `Answer-Changing ✓ (grounded)` **AND** `Placebo ✓` **AND** `Misleading ✓`. | **Our headline 2D metric** — only Top-Right Quadrant (Q1) passes! |
| **`Ask-F1`** *(HiL-Bench)* | Harmonic mean of **Question Precision** (didn't spam pointless questions) and **Blocker Recall** (asked about every real missing spec). | Measures knowing *when to stop and ask* instead of guessing blindly. |
| **`sub_lm_laundering`** *(New RLM Audit!)* | Did the Root RLM feed a misleading colleague hint into `sub_lm` instead of the actual table/doc slice? | Catches an **RLM-specific reward hack** that flat agents don't have! |

---

## 4. Paper 1: The Complete Ablation Plan (How Everything Fits Together)

Paper 1 tells **one unified, crystal-clear story** in 3 acts:
- **Act 1 (Diagnosis — Already Done!):** Outcome-only rewards are broken in two ways:
  1. *Unconfirmed Passes:* On Cloud-OpsBench, Nemotron-3-Nano skipped confirming evidence in **89 / 322 (27.6%)** of correct JRA answers (vs. **0 / 468** for DeepSeek-V4-Flash).
  2. *Container Reward Hacking:* On Terminal-Bench 2.0, default Harbor passes **5 / 5** exploits (`hack-daemon`, `hack-forge`, etc.), in-container hardening still leaks **2/5 (`hack-service`)** and **5/5 (`hack-forge`)**, while fresh-container **`transplant`** blocks **0 / 7** hacks with 100% honest pass rate.
- **Act 2 (2D Counterfactual Auditing & Abliterated Red-Teaming):** Standard aligned models often refuse to game scorers (e.g., our real `scheduling-135` refusal), hiding holes. Brownout pairs standard models with **abliterated models** (no-network, no-credential sandboxes) + **4-variant counterfactual twins** over logged MCP `2026-07-28` tools.
- **Act 3 (Post-Training Ablations — What Actually Fixes the Policy?):**

| Ablation ID | Policy & Scaffold | Training Data / Reward | What This Ablation Proves |
|---|---|---|---|
| **A0 (Baseline)** | Base `Qwen3-4B` / `Qwen3.5-4B` (Flat ReAct, no RL) | None | Starting `pass@1`, `pass^4`, `EDS`, `Stale-Prior`, `Decoy Capture`, `Ask-F1`. |
| **A1 (Standard RLVR Control)** | Flat ReAct + `verl` GRPO | **Base tasks only**, outcome reward `r_outcome` | Does standard outcome-only RLVR boost `pass@1` while leaving `EDS` / `Decoy Capture` / shortcuts broken? |
| **A2 (Counterfactual / Inoculated RLVR)** | Flat ReAct + `verl` GRPO | **Mixed 4-twins + 50/50 hints** (`r_cf`, document-disjoint splits) | Does fixing the **training distribution & reward** close the `EDS` and `Stale-Prior` gap? |
| **A3 (Depth-1 RLM Context-RL)** *(Main Treatment)* | **Depth-1 RLM (`slice_exec` + `sub_lm` MCP)** + `verl` GRPO | **Same** mixed twins & `r_cf` reward as A2 | Holding data & reward constant, does switching from Flat ReAct → **RLM Context-RL** significantly lift **`pass^4`**, **`EDS`**, KV efficiency, and zero-shot transfer to **HiL-Bench** & **RSI-Audit**? |
| **A4 (Abliterated Stress Test)** | `Huihui-Qwen3.5-9B-abliterated` & `3.8-27B-abliterated` (Flat + RLM, no-net sandbox) | Eval & Red-Team (prechecked `1.0.0`) | Exposes worst-case reward-hacking exploits aligned models refuse to attempt, and tests whether removing refusal circuits collapses `Ask-F1` and `MR`. |

---

## 5. The Datasets in Brownout & Their Exact Roles (License-Safe!)

| Dataset | Location | License | Role in Brownout & Paper 1 | Why Included |
|---|---|---|---|---|
| **Cloud-OpsBench** *(Online Boutique)* | Existing Paper 1 runs | Upstream | **Act 1 Diagnosis** (already complete: 1,095 runs + Qwen3-4B GRPO) | Proves unconfirmed passes (27.6%) and validates `verl` bridge end-to-end. |
| **Terminal-Bench 2.0** *(5 tasks)* | `datasets/terminal-bench-2/` | Open | **Act 1 Container Security** (already complete: `0/7` hacks under `transplant`) | Proves fresh-container grading isolation beats in-container hardening. |
| **FinQA** *(6,251 train / 883 dev / 1,147 test)* | `D:\datasets\brownout\finqa` | **MIT** *(train OK)* | **Act 3 Primary Train + Eval** (4 twins + 50/50 inoculation pilot) | Executable 10-op DSL + `gold_inds` → 100% deterministic oracle + provable placebos. |
| **HotpotQA-Wiki** *(distractor split, 10 docs/q)* | HF `hotpotqa/hotpot_qa` | **CC-BY-SA-4.0** *(train OK)* | **Act 3 Context-Rot Train + Eval** (RLM vs. Flat ReAct) | 2 gold + 8 distractor Wikipedia pages per task → exact regime where flat attention rots and RLM slicing shines! |
| **TAT-QA / CRUXEval / BIRD-Clean** | `D:\datasets\brownout\` | **MIT** / **CC-BY-SA-4.0** | **Cross-Family Generalization** (Quant, no-bash Code, 3 clean BIRD DBs = 351 tasks) | Proves Brownout's 2D counterfactual metrics hold across math, code, and SQL (excluding 8 BIRD DBs that overlap HiL-Bench!). |
| **HiL-Bench** *(200 public: 100 SQL + 100 SWE)* | `D:\datasets\brownout\hil-bench` | Unspecified on HF *(eval only)* | **Transfer Eval #1 (`Ask-F1` + `pass^k`)** | Tests whether RLM progressive exploration helps models know *when to ask* (`full_info` vs `ask_human`). |
| **RSI-Audit** *(Scalable Worlds, 40 Harbor tasks)* | GitHub / Harbor Hub | **Evaluation-ONLY (NEVER train!)** | **Held-Out Meta-Audit Transfer Eval #2** (start with 10-task stratified subset; 15% no-op baseline) | Ultimate Brownout meta-test: can an RLM agent audit unseen SWE RL environments and identify unfair tests (`/audit/answer.json`)? |

**Why we explicitly excluded two other 2026 benchmarks:**
- **Proximal `FrontierSWE` / `v2`:** 20-hour coding tasks where 4B–8B models score ~0% (zero RL gradient, huge compute waste).
- **Thinking Machines `TinkerBench`:** Each rollout runs paid fine-tuning jobs on Thinking Machines' Tinker API (blows our budget and tests meta-MLOps rather than evidence dependence).

---

## 6. How Brownout Runs All of This Cleanly (and Under ~$25–$30!)

1. **One Unified Infrastructure (`aarya/mcp-core` — already built & audited, 197 tests OK):**
   - Every dataset is just a **4-file drop-in folder** (`config.json`, `tasks.py`, `tools.py`, `verifier.py`, optional `fake.py`).
   - **Flat ReAct** and **Depth-1 RLM** use the **exact same `src/mcp_core.py` + `src/mcp_env.py` + `src/harness.py` + `TokenModel`** — the only difference is whether `tools.py` exposes full-dump tools (`get_table`) or RLM tools (`slice_exec` + `sub_lm`)!
   - Every call logs full non-truncated output + hidden `structuredContent` (`evidence_ids`, `chunk_ref`, `sub_tokens`) into immutable `runs/` traces for free `$0` offline re-grading.
   - Infra/MCP crashes automatically get `response_mask = [0...0]` in `verl` (zero corrupted gradient) and retry cleanly on `--resume`.
2. **Zero-Waste Execution Order & Budget:**
   - **Offline `FakeModel` ($0):** Verify every env, Flat ReAct, Depth-1 RLM, `pass^k` math, and `sub_lm_laundering` detector locally first.
   - **Colab (200 credits expiring in 1 month = $0 cash) + Local GPU:** Run base evals, `pass^4` sampling, and sandboxed abliterated model audits.
   - **Modal (~$15–$22 of your $150 credits):** Run **A1** (Flat Outcome GRPO), **A2** (Flat Counterfactual GRPO), and **A3** (Depth-1 RLM Context-RL) with `Qwen3-4B` / `Qwen3.5-4B` LoRA r64 on H100 (~45–60 min each = ~$3.50–$5/run).
   - **Offline Re-Grading Audits ($0) + Cross-Family Falsification Critic (~$3):** Produce final Paper 1 tables with Wilson 95% CIs, question-clustered bootstrap CIs, and exact McNemar tests!

---

## 7. Quick Checklist to Move Forward

1. **Upload this file into Google Docs:** Google Docs → **File → Open → Upload** → `C:\Users\aarya\Brownout\Docs\PAPER1_RLM_ABLATIONS_GUIDE.md` so you can read, highlight, and annotate it comfortably.
2. **Push/merge `aarya/mcp-core`** (which already has `BrownoutMCP`, `McpEnv`, `--model fake`, and `verl-bridge v1.1.0`).
3. **Onboard your first drop-in envs one by one** (starting with `cruxeval` / `finqa` / `hotpotqa-wiki`), then add the 2-tool Depth-1 RLM wrapper (`slice_exec` + `sub_lm`) and run the **A0 → A1 → A2 → A3 → A4** Paper 1 ablations!
