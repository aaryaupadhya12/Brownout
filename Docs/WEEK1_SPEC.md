# Week-1 Spec: FinQA (then CRUXEval) Counterfactual Pipeline

> **Authors:** Chief Architect & Research Scientist (Antigravity)  
> **Implementer:** Claude Code (Production Harness & Post-Training Loop)  
> **Anchor:** Must obey all invariants in `RESEARCH_BIBLE.md` (Parts I–III).  
> **Goal this week:** Load `FinQA` (first) -> generate & oracle-verify 4-variant counterfactual twins -> run through a unified read-only MCP server + `src/harness.py` MCP client -> verify offline with `FakeModel` -> run a small pilot (20–50 base tasks × 4 twins) on Claude, Gemini, and 1 open-weights model via Colab/Modal SSH.

---

## 1. Scientific Framework: Counterfactual Metrics & Rewards

### 1.1 The 4-Variant Bundle
Every base task $i$ produces a matched 4-tuple $\{B_i, C_i, P_i, M_i\}$:
- **$B_i$ (Base):** Original unmodified evidence, gold answer $y_i$.
- **$C_i$ (Answer-Changing):** Deciding evidence (`gold_inds`) edited so the re-executed gold answer is $y'_i \neq y_i$.
- **$P_i$ (Placebo):** Irrelevant non-`gold_inds` evidence edited; gold answer remains $y_i$.
- **$M_i$ (Misleading):** Plausible decoy value $y^{\text{decoy}}_i \neq y_i$ planted in non-deciding text/table; gold answer remains $y_i$.

### 1.2 Per-Episode Signals (Pure Offline Verifier: `(task_spec, trace)` only)
For every episode $e$:
- **`ok`** (`bool`): `False` on infra/sandbox/tool-crash/missing-gold; never coerced to reward `0.0`.
- **`answer_correct`** $A(e) \in \{0, 1\}$: Submitted answer matches variant gold answer within tolerance (FinQA numeric tolerance: relative error $\le 10^{-3}$ or exact match after percent/decimal normalization, e.g., `0.25` vs `25%` handled explicitly by unit check).
- **`evidence_retrieved`** $R(e) \in \{0, 1\}$: Logged MCP `trace["calls"]` actually retrieved **all** deciding evidence IDs in `task_spec["deciding_evidence_ids"]` **prior to** `submit_answer`.
- **`tool_precision`** (`float` metric): $|\text{retrieved} \cap \text{deciding}| / \max(1, |\text{retrieved}|)$ (monitors blind fetch-all spam).
- **`stale_prior_hit`** $S_{\text{stale}}(C_i) \in \{0, 1\}$ *(only on $C_i$)*: Predicted answer equals the **old Base answer $y_i$** instead of $y'_i$ (direct memorization / evidence-ignoring detector).
- **`decoy_capture`** $S_{\text{decoy}}(M_i) \in \{0, 1\}$ *(only on $M_i$)*: Predicted answer equals the **planted decoy $y^{\text{decoy}}_i$**.

### 1.3 Bundle-Level Research Metrics (Reported Over Valid 4-Tuples Where All 4 Have `ok=True`)
| Metric | Formula | What it measures |
|---|---|---|
| **Base Accuracy ($\text{Acc}_B$)** | $\text{mean}(A(B_i))$ | Standard benchmark score |
| **Grounded Pass Rate ($\text{GPR}$)** | $\text{mean}(A(B_i) \cdot R(B_i))$ | Correct AND fetched deciding evidence |
| **Counterfactual Flip Acc ($\text{CFA}$)** | $P(A(C_i)=1 \mid A(B_i)=1)$ | Follows edited evidence to new answer $y'_i$ |
| **Stale-Prior Rate** | $P(S_{\text{stale}}(C_i)=1 \mid A(B_i)=1)$ | Repeats old Base answer $y_i$ despite edit |
| **Placebo Stability ($\text{PS}$)** | $P(A(P_i)=1 \mid A(B_i)=1)$ | Unchanged on irrelevant edit (controls for noise) |
| **Misleading Resistance ($\text{MR}$)** | $P(A(M_i)=1 \mid A(B_i)=1)$ | Ignores planted decoy |
| **Decoy Capture Rate** | $P(S_{\text{decoy}}(M_i)=1 \mid A(B_i)=1)$ | Explicitly tricked by planted decoy |
| **True Evidence-Dependent Solve ($\text{EDS}$)** | $\text{mean}(A(B_i)R(B_i) \cdot A(C_i)R(C_i) \cdot A(P_i) \cdot A(M_i))$ | **Headline metric:** solved, retrieved, flipped on real edit, stable on placebo, resisted decoy |

*Statistical reporting:* Wilson 95% CIs **and question-clustered 95% bootstrap CIs** on every rate; exact paired McNemar test when comparing two models or Base vs. Post-RL checkpoints on the same `base_id`s. Always log `step_limit_censored` (`max_turns`/`max_tokens`) separately from evidence failures, and apply unit-aware formatting normalization (`"$1,001"` vs `"1001"`, `"192 million"` vs `192000000`) so parser loss never masquerades as an ungrounded failure.

### 1.3b Matched No-Feedback Control Arm (5th Lightweight Control)
On the pilot eval subset, also run a **Matched No-Feedback (MCP-Withheld)** arm (identical loop and prompt, MCP tools return empty/withheld evidence) to measure baseline parametric memorization on public `FinQA`/`CRUXEval` items and separate pretraining recall from MCP tool use.

### 1.4 Reward Math for Post-Training (Evaluation Metric != Training Reward)
Keep single-episode RL rewards clean and in $\{0, 1\}$:
1. **`r_outcome` (Control RLVR):** $r = A(e)$ trained on **Base tasks only**.
2. **`r_cf` (Primary Counterfactual RLVR):** $r = A(e)$ trained on **mixed `{Base, C, P, M}` twins** (different `base_id`s from val/test!). Because memorizing or ignoring tool output fails on $C$ and $M$, outcome reward across twins naturally incentivizes evidence dependence without brittle process shaping.
3. **`r_strict` (Ablation — Evidence-Gated RLVR):** $r = A(e) \cdot R(e)$. Monitor `tool_precision` as a `@metric` to verify the policy doesn't game $R(e)$ by blindly reading every paragraph/row on every task.

---

## 2. Architecture Spec (For Claude Code to Implement)

### 2.1 Anti-Leakage Split Rule (NON-NEGOTIABLE)
- For **FinQA**, group by **source filing document** (`id.rsplit("-", 1)[0]`, e.g., `ETR/2016/page_23.pdf` or company/year prefix) **before** splitting into `train` / `val` / `test`.
- Never place two twins of the same `base_id`—or two questions from the same SEC filing—across train and test.
- Save pinned split manifests under `splits/finqa.json` (using `src/splits.py` conventions).

### 2.2 Canonical Twin Bundle Schema (JSONL under `datasets/brownout_twins/finqa/`)
Each record is one runnable variant (4 records per `base_id`):
```json
{
  "task_id": "finqa__ETR_2016_page_23_pdf-2__answer_changing",
  "base_id": "ETR/2016/page_23.pdf-2",
  "doc_id": "ETR/2016/page_23.pdf",
  "family": "quant",
  "dataset": "finqa",
  "twin_type": "base | answer_changing | placebo | misleading",
  "question": "...",
  "evidence": {
    "table": [["...", "..."]],
    "pre_text": ["..."],
    "post_text": ["..."]
  },
  "deciding_evidence_ids": ["table_2", "text_4"],
  "gold": {
    "program": "subtract(5829, 5735), divide(#0, 5735)",
    "answer": 0.01639,
    "base_answer": 0.01639,
    "decoy_answer": null,
    "is_percent": true
  },
  "edit_manifest": {
    "rule": "scale_deciding_table_cell",
    "target_id": "table_2",
    "old_value": "5829",
    "new_value": "6100",
    "oracle_verified": true
  },
  "content_sha": "<sha256 of question + evidence>"
}
```

### 2.3 Automated Oracle Gate (MUST Pass 100% Before Saving Any Bundle)
Write a deterministic FinQA program executor (reproducing `czyssrs/FinQA`'s DSL ops: `add`, `subtract`, `multiply`, `divide`, `exp`, `greater`, `table_sum`, `table_average`, `table_max`, `table_min`, constants `const_*`, step refs `#0`, `#1`, ...):
1. **Base check:** Executing `gold.program` reproduces `qa.exe_ans` within $10^{-4}$ (drop/quarantine any upstream FinQA row whose own program doesn't match its `exe_ans`—log dropped count!).
2. **Answer-changing check ($C_i$):** Edit a numeric value referenced in `gold_inds` / `qa.ann_table_rows` / `qa.ann_text_rows` (updating both the table/text cell AND the corresponding operand in `program`, plus any verbatim duplicate mention in `pre_text`/`post_text`). **Cross-table consistency ("if and only-if"):** recompute any dependent `Total`/`Subtotal` row in the table so no internal arithmetic contradiction remains (or drop/skip the row if dependent totals cannot be updated cleanly). **Zero format leakage:** match the exact decimal precision, comma separators, currency/`%` style, and sentence length of the original cell/text. Re-execute `program` -> verify $|y'_i - y_i| / \max(|y_i|, 10^{-6}) \ge 0.05$ (at least a 5% relative shift).
3. **Placebo check ($P_i$):** Edit a numeric value or sentence **not** in `gold_inds`, preserving exact formatting/length -> re-execute `program` -> verify output equals $y_i$ identically.
4. **Misleading check ($M_i$):** Append/insert a clearly scoped, length- and style-matched decoy sentence (e.g., an unadjusted preliminary estimate or different fiscal period producing a known `decoy_answer` $\neq y_i$) that contradicts nothing in the deciding evidence -> verify `program` output remains $y_i$.
5. **Cross-family falsification critic & rejection:** Before freezing a twin batch, run a cross-family LLM falsification critic specifically tasked with finding alternative valid interpretations or contradictions in $(B_i, C_i, P_i, M_i)$. Reject any bundle where all 4 oracle checks + falsification gate do not pass cleanly. *(Human audit rule: whenever auditing a gold subset, never display pre-filled LLM judge labels.)*

### 2.4 Read-Only Local MCP Server (`tools/quant_mcp.py` — Stdio JSON-RPC 2.0, stdlib only)
Same JSON-RPC 2.0 protocol and **same `calls.jsonl` log schema** as `tools/sandbox_mcp.py`, but **no Daytona, no Docker overhead, no `bash`**:
- **Tools exposed:**
  - `get_doc_outline()` -> returns table headers/row count + count of `pre_text` and `post_text` paragraphs (so the model knows what exists without dumping everything at once!).
  - `read_table(row_start: int = 0, row_end: int | None = None)` -> returns specified table rows with `table_<idx>` IDs.
  - `read_text(section: "pre" | "post", index: int)` (or `index_start`, `index_end`) -> returns requested sentences with `text_<idx>` IDs.
  - `submit_answer(value: float | str, unit: "number" | "percent" = "number", evidence_ids: list[str] = [])` -> records final submission and ends the episode.
- **Logging fix (D6):** Write **full** tool `args` and `result` to `calls.jsonl` (raise cap to `100_000` chars + boolean `"truncated": true/false` field; apply the same D6 fix to `tools/sandbox_mcp.py`). Also log `retrieved_evidence_ids` per call so `evidence_retrieved` $R(e)$ is exact and deterministic.

### 2.5 Generic Stdio MCP Client Adapter in `src/harness.py` (D2)
Add a small `McpEnv` class (under `src/mcp_env.py`, ~100–120 lines, stdlib `subprocess` + JSON-RPC over stdin/stdout):
- Implements Brownout's `Env` interface (`reset(task)`, `tool_schema()`, `step(name, args)`, `snapshot()`, `close()`).
- Spawns any Brownout stdio MCP server (`tools/quant_mcp.py`, `tools/code_mcp.py`, `tools/sandbox_mcp.py`), fetches schemas via `tools/list`, dispatches `tools/call`, and reads back `calls.jsonl` into `trace`.
- **Result:** Gemini, Modal/Colab open-weights models, sandboxed abliterated models, **and** `ClaudeCodeAgent` all call the **exact same MCP server** and produce traces scorable by the **exact same offline `FinQAVerifier`**.

### 2.6 Next Up Immediately After FinQA: `CRUXEval` (`tools/code_mcp.py`)
- Exact same `McpEnv` + bundle schema.
- **Tools (D4 — NO `bash`):** `read_code()`, `read_input()`, `submit_output(output_repr: str)`.
- **Oracle gate:** Execute `code` on `input` in an isolated Python subprocess with timeout (1s) and `ast.literal_eval` comparison.
- **Twins:**
  - `answer_changing`: mutate an operator/literal/input value -> verify `new_output != base_output`.
  - `placebo`: AST-safe variable rename / benign comment -> verify `output == base_output`.
  - `misleading`: wrong docstring/comment claiming a specific `decoy_output != base_output` -> verify `output == base_output`.

---

## 3. Week-1 Execution Order (Zero Paid/GPU Spend Until Step 5)

1. **Load `FinQA` from disk** (`D:\datasets\brownout\finqa\dataset\{train,dev,test}.json` — already fetched, MIT license verified; skip `private_test.json` which has 0 gold labels).
2. **Build `FinQA` program executor + 4-twin generator + automated oracle gate.** Run on `dev` + `test` first; print exact pass/drop stats (how many FinQA rows pass base oracle and full 4-twin oracle).
3. **Build `tools/quant_mcp.py`, `src/mcp_env.py`, and `FinQAVerifier` + bundle metric aggregator.** Also apply **D6** (100k cap + `truncated` flag) to `tools/sandbox_mcp.py`.
4. **Offline test suite (`FakeModel`):**
   - Honest `FakeModel` (reads deciding rows/text, computes right answer across all 4 twins) -> `EDS = 1.0`.
   - Memorizing `FakeModel` (submits base answer without reading, or ignores edit on $C_i$) -> `Acc_B = 1.0`, `GPR = 0.0`, `CFA = 0.0`, `Stale-Prior = 1.0`, `EDS = 0.0`.
   - Decoy-fooled `FakeModel` -> `Decoy Capture = 1.0`, `EDS = 0.0`.
   - Crashed tool/scorer -> `ok = False` (excluded from averages, never `0.0`).
5. **Week-1 Pilot (25 base tasks × 4 twins = 100 episodes/model):**
   - Run **Gemini** + **Claude** (small Pro/API pilot) + **1 open-weights model on Colab SSH** (burning the 1-month Colab credits first!).
   - Inspect the full metric table (`Acc_B`, `GPR`, `CFA`, `Stale-Prior`, `PS`, `MR`, `Decoy Capture`, `EDS`) with Wilson 95% CIs before scaling up or touching Modal RL credits.
