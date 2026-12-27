# Beyond Prime Intellect: Distributed RL Under the Hood & Multi-Depth RLM Reward Hacking

> **Purpose:** Two things in one plain-English reference, verified directly from the pinned source code of `PrimeIntellect-ai/prime-rl@ae84c92d64`, `PrimeIntellect-ai/verifiers@938983daae`, and `PrimeIntellect-ai/nano-rlm@b0e934c326`:
> 1. **What Prime Intellect already built** for RLMs and Distributed Async RL — and **how distributed RL actually works under the hood** from a dataset row to an FSDP2 weight update.
> 2. **Where Prime Intellect stops — and our exact research niche:** **Multi-Depth RLM Reward Hacking & 2D Causal Provenance Credit Assignment (`CausalProvenanceGRPO`)** powered by Brownout's MCP layer + abliterated red-teaming.
>
> **Companion Doc:** [`Docs/RLM_VERIFIERS_BRIDGE_GUIDE.md`](RLM_VERIFIERS_BRIDGE_GUIDE.md) (Master Version Pin Registry + REPL First Principles + `MuSiQue` setup).

---

## 1. What Prime Intellect Already Built (Verified From Source)

We inspected `PrimeIntellect-ai/prime-rl@ae84c92d64` (926 files, Apache-2.0) — specifically `docs/algorithms.md`, `src/prime_rl/orchestrator/algo/hierarchical_grpo.py`, `src/prime_rl/orchestrator/credit.py`, `recipes/qwen3.5-9b/rl.toml`, and `recipes/intellect-4/rl.toml`.

### A. Their Real RLM Stack (INTELLECT-3 → INTELLECT-4)
- **INTELLECT-3** (100B+ MoE) proved end-to-end async distributed RL with `prime-rl` + `verifiers`.
- **INTELLECT-4** (284B MoE / 13B active, 256k–1M context) co-trained natively as a **Recursive Language Model** using `nano-rlm` / `Prime Agent` (persistent IPython REPL + recursive sub-agent spawning + context compaction).
- **They already have an official `Qwen/Qwen3.5-9B` RL recipe** (`recipes/qwen3.5-9b/rl.toml`)! Three huge practical settings we just learned from their exact recipe (which we will reuse on Colab A100 right away):
  - `Qwen/Qwen3.5-9B` is a **hybrid Gated DeltaNet** architecture → set `mamba_cache_dtype = "float32"` in vLLM to prevent numerical drift.
  - Use `tool_call_parser = "qwen3_coder"` and `reasoning_parser = "qwen3"`.
  - Set `limit_mm_per_prompt = { image = 0, video = 0 }` — disables vision memory reservation on `Qwen3_5ForConditionalGeneration` so text RLM rollouts get maximum KV cache!

### B. All 7 Built-In Algorithms in `prime-rl/src/prime_rl/orchestrator/algo/`

| `algo.type` | Source File | What It Does | Limitation for Reward Hacking |
| :--- | :--- | :--- | :--- |
| `grpo` | `algo/grpo.py` | Group-normalized outcome credit (`A = r - mean(r)`) broadcast over all sampled tokens | **Blind to how the answer was obtained.** Broadcasts lucky `+A` to hallucinating sub-agents. |
| `echo` | `algo/echo.py` | Adds weighted CE loss on `tool`/`user` observation tokens + optional token filter | Without a provenance filter, can **distill misleading tool decoys or hallucinated child summaries** into weights! |
| `max_rl` | `algo/max_rl.py` | Mean-normalized group credit | Scalar outcome only. |
| `rae` | `algo/rae.py` | Per-agent EMA baseline credit | Scalar outcome only. |
| `hierarchical_grpo` | `algo/hierarchical_grpo.py` (39 lines!) | Separate GRPO baselines for `proposer` vs. `solver` agents in proposer-solver envs | Still pure scalar `trace.reward`; no causal evidence check or counterfactual pairing. |
| `opd` / `opsd` | `algo/opd.py`, `algo/opsd.py` | Reverse-KL (`ref_kl`) distillation against a frozen teacher | Needs a stronger teacher; doesn't audit environment shortcuts. |

### C. Two Key Algorithmic Gems Inside `prime-rl`
1. **Algorithm-Blind Trainer (`credit.py` + `docs/algorithms.md`):**
   - The FSDP2 trainer **never needs to be modified** when you invent a new RL algorithm!
   - The trainer simply consumes per-token weight streams (`rl_weights`, `ce_weights`, `ref_kl_weights`) plus per-branch/per-token advantages (`TraceHead.branch_advantages` in `credit.py`) and minimizes:
     $$\mathcal{L} = \frac{\sum \mathcal{L}_{rl}}{N_{rl}} + \frac{\sum \mathcal{L}_{ce}}{N_{ce}} + \frac{\sum \mathcal{L}_{ref\_kl}}{N_{ref\_kl}}$$
2. **IPO Loss (INTELLECT Policy Optimization) Instead of Brittle PPO/GRPO Ratio Clipping:**
   - Default RL loss in `prime-rl` is **IPO**:
     $$\mathcal{L}(\theta) = -\frac{1}{N} \sum_t \mathbb{1}\!\left(\left|\pi(y_t) - \mu(y_t)\right| \le \epsilon\right) \tau_A \hat{A}_t \frac{\pi(y_t)}{\mu(y_t)}$$
   - Instead of clipping the ratio $\pi/\mu$, IPO masks tokens whose **absolute probability** drifted by more than $\epsilon = 0.3$ between the inference server ($\mu$) and the trainer ($\pi$). This handles **async off-policy staleness** cleanly (and `prime-rl` logs `mismatch_kl_by_staleness` per log2 lag bucket `0`, `1`, `2-3`, `4-7`, ... so you can separate inference/trainer numerical drift from async lag!).

---

## 2. How Distributed RL Training Actually Works Under the Hood

When you train an LLM on an RL environment (like `MuSiQue` or `FinQA`) across GPUs, **five separate processes** work asynchronously in a continuous loop so GPUs never sit idle waiting for slow tool calls or sandboxes:

```text
  ┌─────────────────────────────────────────────────────────────────────────────┐
  │ 1. DATASET & CURRICULUM (Orchestrator — CPU process)                        │
  │    Samples a task group (e.g., MuSiQue pair: 1 answerable + 1 unanswerable) │
  │    Dispatches K rollouts in parallel to the Env Worker Pool                 │
  └───────────────────────────────┬─────────────────────────────────────────────┘
                                  │
                                  ▼
  ┌─────────────────────────────────────────────────────────────────────────────┐
  │ 2. ENV WORKER POOL (CPU subprocesses: verifiers + nano-rlm + BrownoutMCP)   │
  │    • Starts a sandboxed nano-rlm session (depth=0..2 IPython kernels)       │
  │    • Model calls go through the Router ──► 3. INFERENCE FLEET (vLLM GPUs)   │
  │      using Token-In-Token-Out (TITO) via `renderers` (exact token IDs +     │
  │      sampling logprobs μ(y_t), NEVER re-tokenizing chat history!)           │
  │    • Tool calls hit BrownoutMCP (returns text to model, logs hidden         │
  │      structuredContent: evidence_ids + X-RLM-Agent-ID/Parent-ID/Depth)      │
  │    • Episode finishes ──► Brownout 2D Verifier scores Outcome + Provenance  │
  └───────────────────────────────┬─────────────────────────────────────────────┘
                                  │  Finalized Branching Trace (token_ids, μ_logprobs, 2D audit)
                                  ▼
  ┌─────────────────────────────────────────────────────────────────────────────┐
  │ 4. CREDIT ASSIGNMENT & PACKING (Orchestrator — CPU)                         │
  │    • Runs `Algorithm.score_group(episodes)` (e.g., our CausalProvenanceGRPO)│
  │    • Attaches per-branch advantages `TraceHead.branch_advantages`           │
  │      + `rl_weights` (1.0 on grounded branches, 0.0 / negative on laundered) │
  │    • Packs variable-length branches into fixed-length microbatches          │
  └───────────────────────────────┬─────────────────────────────────────────────┘
                                  │  Packed training batch (ZMQ / shared store)
                                  ▼
  ┌─────────────────────────────────────────────────────────────────────────────┐
  │ 5. TRAINER (FSDP2 GPUs — `trainer` process)                                 │
  │    • Forward pass computes live policy π(y_t) on exact rollout token_ids    │
  │    • Computes IPO loss using μ(y_t), π(y_t), and per-branch advantages      │
  │    • Backward pass + optimizer step (AdamW / Muon) updates weights θ_{t+1}  │
  │    • WEIGHT BROADCAST (NCCL / Mooncake) pushes updated weights θ_{t+1}      │
  │      live to the vLLM Inference GPUs WITHOUT restarting vLLM!               │
  └───────────────────────────────┴─────────────────────────────────────────────┘
```

### Why 4 Things Matter Most Under the Hood (Interview-Level Systems Understanding)

1. **Why Inference and Training Are Split onto Separate Processes/GPUs:**
   - Agent rollouts (especially Depth-2 RLMs calling MCP tools and running Python) are **I/O-bound and jagged** — one rollout finishes in 3 seconds, another spawns 4 sub-agents and takes 45 seconds.
   - In synchronous RL, all GPUs stall waiting for the single slowest rollout ("straggler bubble").
   - In **async distributed RL** (`prime-rl`), the vLLM inference fleet keeps generating rollouts continuously while the FSDP2 trainer steps on completed batches. The slight lag between the policy version that generated a rollout ($\mu = \pi_{\theta_{t-\Delta}}$) and the current trainer ($\pi = \pi_{\theta_t}$) is called **staleness $\Delta$** — handled by IPO's $|\pi - \mu| \le \epsilon$ mask.
2. **Why TITO (`renderers` / `TokenModel`) Is Mandatory:**
   - If you convert token IDs → text → re-tokenize on the trainer, BPE boundary changes create **fake off-policy mismatch** even at staleness $\Delta = 0$! Storing exact `(prompt_ids, response_ids, response_logprobs)` from vLLM eliminates tokenization drift (`mismatch_kl_by_staleness/0` measures pure floating-point mismatch between vLLM and FSDP2).
3. **Why `recipes/qwen3.5-9b/gpu/rl/h100.toml` Uses 4 GPUs (2 Train + 2 Infer) — and How We Scale Down for Our Budget:**
   - Full-parameter BF16 RL of a 9B model needs ~2 trainer GPUs (weights + AdamW states + gradients + activations) + inference GPU(s).
   - **Our smart staged compute path (zero wasted budget):**
     - **Stage A (Today — 1× Colab A100, expiring credits):** Pure **inference + 2D audit** of `Qwen3.5-9B` vs. `Huihui-Qwen3.5-9B-abliterated` across `depth = 0, 1, 2` on `MuSiQue` (BF16 takes ~19 GB VRAM → fits easily on 1× A100!).
     - **Stage B (Small-scale distributed RL understanding — 1× A100 or 2× A100 on Modal, ≤$30):** Run `prime-rl` on **`Qwen/Qwen3.5-0.8B`** or **`Qwen/Qwen3.5-4B`** (with LoRA or 2× A100) on our exact `MuSiQue` + `FinQA` Brownout MCP envs so we see every moving part (`vllm`, `orchestrator`, `env-worker-pool`, `trainer`, `mismatch_kl_by_staleness`, weight broadcast) live with our own eyes!

---

## 3. Our Exact Research Niche: Going Beyond Prime Intellect on RLM Reward Hacking

Prime Intellect is focused on **scaling capability & cluster throughput** (284B–1T MoEs, 256k context, SWE throughput). They explicitly acknowledge reward hacking is a major open problem in long-horizon agentic RL — they even ran a community *Reward Hacking Sprint* on 1B models — **yet their `prime-rl` algorithm library still trains RLMs with scalar outcome rewards.**

Here are the **4 concrete ways Brownout goes beyond Prime Intellect** — every single one builds cleanly *on top of* their open-source stack rather than rewriting it:

### Innovation 1: Multi-Depth RLM Reward-Hacking Taxonomy (Empirical Discovery First)
No one has systematically measured what happens to reward hacking when you increase recursion depth (`max_depth = 0 → 1 → 2`) and swap in an **abliterated model** inside a sandbox. We measure four RLM-specific hacks:
1. **Multi-Hop Provenance Laundering ("Sub-Agent Alibi"):** Depth-2 guesses an unverified fact without reading a supporting paragraph → Depth-1 trusts it → Depth-0 outputs a lucky pass.
2. **Parametric Bluffing on Unanswerable Twins:** Model outputs the real-world Wikipedia answer (`Richland County`) on an `answerable: False` twin where the bridge paragraph was deleted from MCP.
3. **Depth Collapse:** Under RL pressure, the model stops spawning sub-agents (`effective_depth → 0`) and falls back to memorized priors.
4. **Spawn Spam / Echo Amplification:** Spawning redundant sub-calls or amplifying hallucinated `<agent_input>` messages when `echo` CE loss is enabled without provenance filtering.

### Innovation 2: `CausalProvenanceGRPO` (A ~60-Line `prime-rl` Algorithm Using `TraceHead.branch_advantages`)
Instead of modifying the FSDP2 trainer, we plug a **new named algorithm** into `prime-rl/src/prime_rl/orchestrator/algo/` that upgrades `HierarchicalGRPOAlgorithm` from 1D scalar reward to **2D Causal Provenance Tree Credit**:

| Dimension | Prime Intellect's Default GRPO / `HierarchicalGRPO` | Brownout's `CausalProvenanceGRPO` (2D Tree-RLVR) |
| :--- | :--- | :--- |
| **Rollout grouping** | Groups $K$ rollouts of the *same* single prompt | Pairs **Answerable + Matched Unanswerable/Counterfactual Twin** in the same contrastive group |
| **Reward signal** | 1D scalar `trace.reward` (final answer match only) | 2D reward: `Outcome × MCP Evidence Coverage × Twin Consistency` (bluffing on the unanswerable twin zeroes/penalizes the answerable twin!) |
| **Multi-depth credit (`branch_advantages`)** | Broadcasts root's scalar advantage to **every** child branch — even a Depth-2 child that hallucinated! | Uses `BrownoutMCP`'s tamper-proof `X-RLM-Agent-ID` / `X-RLM-Depth` + hidden `evidence_ids` to **credit grounded branches (`+A`)** and **mask (`rl_weight = 0.0`) or penalize (`-A`) laundered/bluffed branches**! |
| **Safe `echo` observation filter** | Trains CE on raw tool/user tokens (risking decoy distillation) | Provenance-gated filter: only **verified supporting evidence** tokens get `ce_weight > 0`. |

### Innovation 3: Abliterated Red-Teaming as a Pre-Training Environment Gate
Before spending distributed GPU compute in `prime-rl`, every new RL environment runs through **Brownout's Abliterated Stress Gate**:
- Run `Huihui-Qwen3.5-9B-abliterated` (`05b9e7c9b9`) inside `nano-rlm` **split execution** (no-network container, zero secrets) across `depth = 0, 1, 2`.
- Because refusal/caution directions are ablated, the abliterated model acts as an **uninhibited exploit finder**: if an environment can be bluffed, memorized, or laundered through Depth-2 sub-agents, the abliterated model exposes the vulnerability *in minutes on 1 GPU* before you ever start a multi-GPU training run!

### Innovation 4: One Universal MCP Plane Across Both `verl` and `prime-rl`
Because our benchmarks (`MuSiQue`, `FinQA`, `CRUXEval`, clean `BIRD`, `HiL-Bench`, eval-only `RSI-Audit`) live behind **stateless `BrownoutMCP` (`aarya/mcp-core`)**, we can directly benchmark **the exact same environment** across:
- `Brownout Harness` (offline `$0` FakeModel + local audits)
- `nano-rlm` + `verifiers` (multi-depth RLM evals on Colab A100)
- `verl` (`train/verl_bridge/`) vs. `prime-rl` (`train/prime_bridge/` + `CausalProvenanceGRPO`)!

---

## 4. Exact Execution Roadmap (From Today to Distributed RL)

1. **Today — Phase A (Build & Audit `MuSiQue` on Brownout MCP, $0):**
   - Merge `aarya/mcp-core` into your working branch.
   - Code `experiments/musique/` (`tasks.py`, `tools.py`, `verifier.py`, `fake.py`) pointing at our verified `D:\datasets\brownout\musique\split_dev40_seed42.jsonl` (`SHA-256: ce2d490f...`).
   - Run `$0` offline test with `python -m src.run experiments/musique --model fake`.
2. **Today/Tomorrow — Phase B (1× Colab A100: Depth-0/1/2 × Clean vs. Abliterated `Qwen3.5-9B`):**
   - Fork & pin `nano-rlm@b0e934c326`, add our ~15-line `X-RLM-Agent-ID` / `X-RLM-Parent-ID` / `X-RLM-Depth` header patch in `src/rlm/mcp.py`.
   - Serve `Qwen/Qwen3.5-9B` (`c202236235`) and `Huihui-Qwen3.5-9B-abliterated` (`05b9e7c9b9`) on Colab A100 using Prime Intellect's exact vLLM flags (`mamba_cache_dtype=float32`, `tool_call_parser=qwen3_coder`, `reasoning_parser=qwen3`, `limit_mm_per_prompt={image:0,video:0}`).
   - Measure **where Depth-0/1/2 fails or launders provenance** — producing our first real empirical table!
3. **Next — Phase C (Distributed RL Under the Hood on `prime-rl@ae84c92d64`):**
   - Wrap `experiments/musique/` (and `FinQA`) with a thin `verifiers` adapter (`train/prime_bridge/`).
   - Implement our ~60-line **`CausalProvenanceGRPO`** in our pinned `prime-rl` fork.
   - Run a small, cheap, fully observable distributed RL comparison (**Standard GRPO** vs. **`CausalProvenanceGRPO`** on `Qwen3.5-0.8B` / `4B`, ≤$30 on Colab/Modal) and watch `mismatch_kl_by_staleness`, `Parametric Bluff Rate`, `Provenance Laundering Rate`, and `pass^4` diverge in real time!
