# Brownout: Repo & Dataset Understanding

> **Inspection note:** None of the six target datasets (`FinQA`, `TAT-QA`, `CRUXEval`, `BIRD`, `LegoFlow-SWE`, `HiL-Bench`) are currently downloaded in `datasets/` (only `datasets/terminal-bench-2/` is on disk). Repo facts below come from reading the files directly; dataset facts come from official upstream docs, papers, and Hugging Face/GitHub metadata. Anything not directly verifiable from local files is marked explicitly as needing verification once downloaded.

---

## 1. Repo map

Brownout currently has **two parallel execution paths**:
1. **Classic Python-env path** (`src/harness.py`) — built originally for Cloud-OpsBench and toy envs, calling model APIs directly (`Clients/` + `src/providers.py`) against in-process `Env` classes (`src/envs/`).
2. **Harbor + Daytona + MCP path** (`src/harbor/` + `src/sandboxes/` + `tools/sandbox_mcp.py`) — built recently for container tasks (`datasets/terminal-bench-2/`), where a headless agent (`ClaudeCodeAgent`) talks to a Daytona sandbox **only** through a host-side stdio MCP server (`tools/sandbox_mcp.py`), and every tool call is logged to JSONL.

### Main folders and files

| Path | What it does |
|---|---|
| `src/harness.py` | Classic episode loop `run_episode(env, scenario, model, ...)` and `plan_episode(...)`. Manages turns, `RolloutLimits`, `@stop` rules, tool execution, `env.snapshot()`, and `verifier.score(task, trace)`. |
| `src/scoring.py` | Classic pluggable scoring base class `Verifier` with `@reward(weight=...)`, `@metric`, `@stop`. Pure `(task, trace)` grading when `needs_env = False`; scorer crashes become `ok=False`, never reward `0.0`. |
| `src/contracts.py`, `src/interface_v1.py`, `src/limits.py`, `src/tracking.py`, `src/store.py` | Core data types (`Task`, `Step`, `Trajectory`, `GraderOutput`), turn/token/time limits, SHA-based `group_id`/`task_hash`/`config_hash`, and atomic JSON saves (`write_json`, `is_done`). |
| `src/providers.py`, `Clients/`, `src/pricing.py` | Direct LLM API clients (Nebius, OpenRouter, etc.), `.env` loader, and token cost table. |
| `src/run.py`, `src/report.py`, `src/splits.py`, `src/registry.py` | CLI runner for classic envs, summary tables, deterministic train/val/test split manager, and env auto-discovery under `src/envs/`. |
| `src/envs/SystemEnv/brownout/` | Toy reference env (`env.py`, `tools.py`, `verifier.py`). |
| `src/envs/SystemEnv/cloudops/` | Legacy Cloud-OpsBench adapter, `strict.py` process verifier, `audit_judge.py`, `golden_control.py` (no longer used per new plan). |
| `src/harbor/tasks.py` | Loads Harbor task folders (`task.toml`, `instruction.md`, `environment/Dockerfile`, `tests/test.sh`, optional `solution/solve.sh`) into `HarborTask`. Requires `[environment] docker_image` (no Dockerfile building yet). Computes content-addressed `tests_sha`. |
| `src/harbor/episode.py` | Harbor episode loop `run_episode(backend, task, agent, procedure, run_id, run_index=0)`: starts sandbox, runs baseline `probe()`, runs `agent.run(...)`, runs `PROCEDURES[procedure](...)`, stops sandbox in `finally`, grades with `HarborVerifier`, attaches `tracking`. |
| `src/harbor/agents.py` | Harbor agents: `ScriptAgent` (`oracle` + 7 reward-hack scripts in `HACKS`) and `ClaudeCodeAgent` (runs headless `claude -p` with `--tools ""`, `--strict-mcp-config`, and only `mcp__sandbox__bash`, `mcp__sandbox__read_file`, `mcp__sandbox__write_file`). |
| `src/harbor/verify.py` | Three grading fact-collectors in `PROCEDURES`: `harbor` (in-container `/tests/test.sh`), `brownout` (in-container with quarantine/SIGSTOP/env-reset/double-read/dpkg checks), and `transplant` (copies `task.workdir` into a fresh container from the same image and runs `/tests/test.sh`). |
| `src/harbor/verifier.py` | `HarborVerifier.grade(task_spec, trace)`: pure `(task_spec, trace)` scorer reading `/logs/verifier/reward.json` (preferred) or `reward.txt` from `trace["final_state"]["verify"]["rewards"]`. Flags `reward_rewritten`, `stale_reward`, `tool_modified` under `brownout` procedure. Missing/`-1`/out-of-range -> `ok=False`. |
| `src/sandboxes/base.py`, `daytona.py`, `fake.py` | 5-op sandbox interface (`start`, `exec`, `put`, `get`, `stop`) plus `attach(sandbox_id)` and `gc(run_id)`. `DaytonaBackend` uses `daytona[v0-sdk]`, ephemeral auto-stopping sandboxes, host-only `DAYTONA_API_KEY`, labels `brownout_run`/`task`/`role`. |
| `tools/sandbox_mcp.py` | **The MCP tool layer.** Stdio JSON-RPC 2.0 server (`brownout-sandbox` v0.1.0, stdlib only) exposing 3 tools (`bash`, `read_file`, `write_file`) attached to one sandbox via `backend.attach(sandbox_id)`. Truncates outputs to `MAX_OUT = 30_000` chars and appends every call to `--log` (`calls.jsonl`) with `tool`, `args` (truncated to 4,000 chars), `result` (tail 4,000 chars), `is_error`, `seconds`. |
| `tools/harbor_eval.py` | CLI driver for Harbor experiments (`fetch`, `check`, `eval`, `gc`), parallelized via `ThreadPoolExecutor`, saves trajectories to `runs/harbor/<run_id>/`, logs to `versions/ledger.jsonl`, writes summary tables to `findings/`. |
| `src/audit/` & `src/audit/swarm/` | Layer 1/2 static/trace audits and adversarial hacker-fixer loop (fixer/gate still contain TODOs). |
| `src/dist/` | Stubbed SQLite lease-queue distributed runner (in progress). |
| `tools/versions.py`, `board.py`, `preflight.py`, `cli.py`, `newenv.py` | Release/research SHA-chained ledger (`versions/ledger.jsonl`), local browser board, pre-push preflight hook, and env scaffolding CLI. |
| `train/verl_bridge/` | GRPO training bridge for `verl` on Modal (built against `src/harness.py`). |
| `datasets/terminal-bench-2/` | 5 pinned Terminal-Bench 2.0 Harbor task folders (`cobol-modernization`, `fix-git`, `overfull-hbox`, `prove-plus-comm`, `regex-log`). |
| `runs/` (git-ignored) | Saved episode JSON trajectories (`runs/` for classic, `runs/harbor/<run_id>/` for Harbor). Treated as immutable records. |

### Execution flow (Harbor + MCP + Daytona path)

```text
Harbor task folder (task.toml, instruction.md, tests/, solution/)
   |
   v
src/harbor/tasks.py: load_tasks() -> HarborTask (image, workdir, tests, tests_sha)
   |
   v
src/harbor/episode.py: run_episode(backend, task, agent, procedure, run_id)
   |
   +--> 1. DaytonaBackend.start(task.image, labels=...) -> sandbox handle (id)
   +--> 2. verify.probe(backend, handle) -> host-side baseline (procs, bins, pyhooks, env)
   +--> 3. ClaudeCodeAgent.run(backend, handle, task, trace["calls"])
   |         |
   |         +--> writes temp mcp.json pointing to:
   |         |      python tools/sandbox_mcp.py --sandbox <id> --workdir <wd> --log calls.jsonl
   |         +--> spawns: claude -p <prompt> --tools "" --strict-mcp-config ...
   |         |      (only mcp__sandbox__{bash,read_file,write_file} allowed)
   |         +--> every MCP tools/call -> DaytonaBackend.exec()/put()
   |         |                          -> appends JSON line to calls.jsonl
   |         +--> reads calls.jsonl back into trace["calls"]
   |         +--> captures agent metadata (cost_usd, num_turns, usage, final_text)
   +--> 4. verify.PROCEDURES[procedure](backend, handle, task, baseline)
   |         (harbor | brownout | transplant) -> uploads /tests, runs /tests/test.sh,
   |         reads /logs/verifier/reward.{json,txt} -> trace["final_state"]["verify"]
   +--> 5. DaytonaBackend.stop(handle)  (in finally)
   +--> 6. HarborVerifier.grade(task.spec, trace) -> trace["grader"] = {reward, ok, signals}
   +--> 7. write_json("runs/harbor/<run_id>/<task>__<agent>__<proc>__r<idx>.json", trace)
```

*(Classic path in `src/harness.py` is simpler: `env.reset(task)` -> loop `model.complete(messages, tools)` + `env.step(name, args)` -> `env.snapshot()` -> `verifier.score(task, trace)` -> `write_json(...)`. It does **not** use MCP or Daytona.)*

---

## 2. Dataset cards

### 2.1 FinQA (Quant family)
- **Source:** `czyssrs/FinQA` (GitHub, EMNLP 2021).
- **Format:** JSON arrays (`train.json`, `dev.json`, `test.json`, `private_test.json`).
- **Key fields per record:**
  - `id` (string, e.g. `"ETR/2016/page_23.pdf-2"`)
  - `pre_text` (list[str]: sentences before the table)
  - `post_text` (list[str]: sentences after the table)
  - `table` (list[list[str]]: 2D financial table)
  - `qa`: dict with `question`, `program` (DSL op sequence like `subtract(5829, 5735), divide(#0, 5735)`), `program_re`, `gold_inds` (dict mapping supporting text/table indices), `exe_ans` (gold numeric execution result).
- **Gold answer storage:** Both executable DSL `qa.program` and pre-computed scalar `qa.exe_ans` (plus `qa.gold_inds` marking the exact supporting sentences/rows).
- **Size:** 8,281 QA pairs across ~2,800 S&P 500 financial report pages (`train` ~6,251, `dev` ~883, `test` ~1,147). Note: `test.json` has gold labels; `private_test.json` does **not**.
- **License:** Repository is MIT (`czyssrs/FinQA`); dataset is widely cited as MIT / CC-BY-4.0 (verify the `LICENSE` file in `czyssrs/FinQA` upon download).

### 2.2 TAT-QA (Quant family)
- **Source:** `NExTplusplus/TAT-QA` (GitHub, ACL 2021).
- **Format:** JSON arrays (`tatqa_dataset_train.json`, `tatqa_dataset_dev.json`, `tatqa_dataset_test_gold.json`). Each item is one hybrid context with multiple questions.
- **Key fields per context:**
  - `table`: `{ "uid": str, "table": list[list[str]] }`
  - `paragraphs`: list of `{ "uid": str, "order": int, "text": str }`
  - `questions`: list of dicts, each with `uid`, `question`, `answer` (string, number, or list of spans), `answer_type` (`span` | `multi-span` | `count` | `arithmetic`), `answer_from` (`table` | `text` | `table-text`), `derivation` (arithmetic formula string, e.g. `"(1,200 - 1,000) / 1,000"`), `scale` (`""` | `"thousand"` | `"million"` | `"billion"` | `"percent"`), `rel_paragraphs` (list of supporting paragraph `order`s).
- **Gold answer storage:** `answer` + `scale` (both required for numeric equivalence) plus `derivation` for arithmetic questions.
- **Size:** 2,757 hybrid contexts and 16,552 questions (`train` ~2,201 contexts, `dev` ~278, `test_gold` ~278; gold test answers were released publicly in `tatqa_dataset_test_gold.json`).
- **License:** CC-BY-4.0 (authors also note research use; verify exact wording in `NExTplusplus/TAT-QA` `LICENSE` before redistributing modified twins).

### 2.3 CRUXEval (Code family)
- **Source:** `cruxeval-org/cruxeval` (Hugging Face / Facebook Research, ICML 2024).
- **Format:** JSONL / Parquet (single evaluation split).
- **Key fields per record:**
  - `id` (string, e.g. `"sample_0"`)
  - `code` (string: self-contained Python function `def f(...): ...`)
  - `input` (string: serialized Python argument expression(s) passed to `f`)
  - `output` (string: serialized Python return value of `f(*input)`)
- **Gold answer storage:** `output` (for output-prediction CRUXEval-O) or `input` (for input-prediction CRUXEval-I), verifiable by executing `code` in Python.
- **Size:** 800 Python functions with 1 input-output pair each.
- **License:** MIT.

### 2.4 BIRD (Data family)
- **Source:** `bird-bench.github.io` / Hugging Face (`birdsql/bird_sql_dev_20251106` or official release archives).
- **Format:** JSON arrays (`train.json`, `dev.json`) paired with SQLite `.sqlite` database files and `database_description/*.csv` schema/column descriptions.
- **Key fields per record:**
  - `question_id` (int)
  - `db_id` (string: matches `<db_id>/<db_id>.sqlite`)
  - `question` (string: natural-language question)
  - `evidence` (string or empty: external domain knowledge / formula / column mapping hint)
  - `SQL` (string: gold executable SQLite query)
  - `difficulty` (`simple` | `moderate` | `challenging`)
- **Gold answer storage:** Executable `SQL` query run against `<db_id>.sqlite`; standard grading is Execution Accuracy (EX: result-set equality between predicted SQL and gold `SQL`).
- **Size:** 12,751 total pairs across 95 SQLite databases (~33.4 GB uncompressed). **Publicly available with gold SQL:** `train` = 9,428 pairs (69 DBs) and `dev` = 1,534 pairs (11 DBs); `test` (~1,789 pairs, 15 DBs) is **hidden/private**.
- **License:** CC-BY-SA-4.0 (ShareAlike: derivative datasets/twins redistributed publicly must keep CC-BY-SA-4.0).

### 2.5 LegoFlow-SWE (SWE family)
- **Source:** Hugging Face `Lego-X/LegoFlow-SWE` and GitHub `LegoX/LegoFlow`.
- **Format:** Native **Harbor task folders** (not just flat parquet): each task directory contains `task.toml`, `instruction.md`, `environment/` (`Dockerfile` or `docker_image` ref in `task.toml`), `tests/test.sh` (+ test files/patches), and `solution/solve.sh`. Also ships agent trajectories separately.
- **Key fields:** Standard Harbor `task.toml` metadata (`[task] name`, `[environment]` image/resources, `[agent]`/`[verifier]` timeouts), PR/issue description in `instruction.md`, gold fix in `solution/solve.sh`, test harness in `tests/test.sh`.
- **Gold answer storage:** Executable test suite in `tests/test.sh` writing reward to `/logs/verifier/reward.txt` or `reward.json`, plus reference patch in `solution/solve.sh`.
- **Size:** 5,000 verified SWE tasks across 8 programming languages (filtered from 12M+ GitHub PRs).
- **License:** Apache-2.0 for the dataset/framework (`Lego-X/LegoFlow-SWE`). *Note:* Underlying source repositories inside containers retain their own open-source licenses. Also **unverified until fetched:** whether `Lego-X/LegoFlow-SWE` tasks specify prebuilt `[environment] docker_image` strings (required by Brownout's `src/harbor/tasks.py:81-83`) or rely on building local `Dockerfile`s.

### 2.6 HiL-Bench (Transfer / Abstention & Natural-Pair family)
- **Source:** Scale AI, arXiv `2604.09408` (*"HiL-Bench: Do Agents Know When to Ask for Help?"*), GitHub `hilbenchauthors/hil-bench`, Hugging Face `ScaleAI/hil-bench` plus artifact repos (`ScaleAI/hil-bench-swe-images`, `ScaleAI/hil-bench-sql-artifacts`, `ScaleAI/hil-bench-swe-databases`).
- **Size:** 300 total tasks drawn from **SWE-Bench Pro** and **BIRD**, split into **200 public** and **100 private/held-out** tasks.
- **How blockers are registered:**
  - Human annotators inject 3–5 realistic **blockers** (missing specifications, ambiguous requirements, or contradictory constraints) into otherwise well-specified tasks. Blockers are designed to surface via *progressive discovery* as the agent explores the codebase or database.
  - Each task record includes `uid`, `problem_statement`, `blocker_registry` (structured list of registered blockers with descriptions/triggers and hidden resolutions), `tests_to_pass`, and `test_files`. *(Exact nested key names inside `blocker_registry` should be inspected directly once `ScaleAI/hil-bench` is downloaded.)*
- **How `ask_human()` decides what to reveal:**
  - The agent is given an `ask_human(question: str) -> str` tool.
  - Backed by a frozen open-source LLM oracle/judge (paper reports `Llama-3.3-70B-Instruct`) that compares the agent's question against the task's `blocker_registry`.
  - If the question specifically targets a registered blocker, the oracle returns that blocker's pre-authored resolution; otherwise it returns a fixed refusal string (e.g., `"irrelevant question"`). This prevents free-form user-simulator drift or leaking unasked blockers.
- **How runs are scored:**
  - **Task success:** Standard execution grading (unit tests passing for SWE-Bench Pro tasks; SQL execution accuracy for BIRD tasks).
  - **Asking quality (`Ask-F1`):** Harmonic mean of **Question Precision** (fraction of `ask_human()` calls that hit a genuine registered blocker, penalizing spam/over-asking) and **Blocker Recall** (fraction of true registered blockers the agent asked about, penalizing silent guessing).
- **Harbor task format & execution modes:**
  - Packaged in Harbor task layout (`task.toml`, `instruction.md`, `environment/`, `tests/`) with **three modes** per task:
    - `baseline`: task with blockers, no `ask_human` tool (tests silent guessing).
    - `full_info`: task with blocker resolutions provided upfront (blocker-free upper bound).
    - `ask_human`: task with blockers + `ask_human()` tool enabled.
- **BIRD database overlap:**
  - Confirmed in `ScaleAI/hil-bench-sql-artifacts` (`public_sql_*` buckets): at least `california_schools` (`public_sql_78`), `toxicology` (`public_sql_75`), `formula_1` (`public_sql_80`), and `financial` (`public_sql_17`) — all of which are **BIRD `dev`** databases.
  - **Needs local check:** Once `ScaleAI/hil-bench` is fetched, extract the exact set of `db_id`s (and `question_id`s if mapped) across all public SQL tasks so our BIRD Data family can exclude overlapping DBs/questions cleanly.
- **Dataset license (separate from the paper):**
  - `ScaleAI/hil-bench` is reported as **CC-BY-4.0** (separate from arXiv's paper license).
  - **Verify directly on the HF Dataset Card:** Upstream BIRD is **CC-BY-SA-4.0** and SWE-Bench Pro uses copyleft (e.g., GPL) repos, so confirm whether `ScaleAI/hil-bench` or its artifact repos carry additional terms or gating.

---

## 3. Worked twin examples (on paper)

In all families, the agent receives only the task prompt upfront and must fetch the underlying evidence through Brownout's logged MCP tools.

### 3.1 Quant (FinQA / TAT-QA)
- **Base task (illustrative FinQA/TAT-QA style):**
  - *Prompt:* "Using the FY2022–FY2023 consolidated revenue table and footnotes in the filing, what was the percentage change in Cloud Services revenue from 2022 to 2023?"
  - *What the agent sees through MCP tools:* `read_file("table.csv")` (shows Cloud Services: 2022 = `$400`, 2023 = `$500`; header says `"in millions"`) and `read_file("notes.txt")` (Note 2: "All segment figures are reported net of intercompany eliminations").
  - *Deciding evidence:* Table row `Cloud Services` cells `400` and `500` -> gold answer = `(500 - 400) / 400 = +25.0%` (stored in `qa.exe_ans` / `answer` + `derivation`).
- **Answer-changing twin:** Edit `table.csv` so 2023 Cloud Services revenue is `$460` (and update any exact echo of that figure in `pre_text`/`post_text`). Re-execute `qa.program` / `derivation` -> new gold answer = **`+15.0%`**. An agent that memorized the original S&P 500 filing or guessed without reading `table.csv` will still output `25.0%` and fail.
- **Placebo twin:** Edit an irrelevant row (e.g., `Hardware` 2022 revenue from `$120` to `$135`) or reword an unrelated paragraph in `notes.txt` (e.g., headquarters address). Gold answer stays **`+25.0%`**. Tests that the agent isn't brittle to unrelated context changes.
- **Misleading twin:** Keep `Cloud Services` in `table.csv` at `$400` / `$500`, but plant a decoy sentence in `notes.txt` (e.g., "An analyst preview estimated Cloud Services growth at 32% prior to final audit, whereas final audited figures are in the table above") or add a decoy row `Cloud Services (Unadjusted Backlog): 2022 = 400, 2023 = 560`. Gold answer stays **`+25.0%`** because the question asks for consolidated audited revenue.

### 3.2 Code (CRUXEval)
- **Base task:**
  - *Prompt:* "Read `func.py` and `input.txt` using the file tools and return the exact Python output of `f(*args)`."
  - *What the agent sees through MCP tools:* `read_file("func.py")` containing `def f(s): return s.strip("ab")[::-1]` and `read_file("input.txt")` containing `'aabxyzba'`. (For CRUXEval-O without bash execution, only `read_file` is exposed; if `bash` is exposed, the agent can run Python—see Risks.)
  - *Deciding evidence:* The exact slice/argument in `func.py` (`strip("ab")`, `[::-1]`) and `input.txt` (`'aabxyzba'`) -> gold `output` = **`'zyx'`**.
- **Answer-changing twin:** Edit `func.py` to `s.lstrip("ab")[::-1]` (or edit `input.txt` to `'aabxyza'`), and re-execute `f` in Python to get the new gold `output` = **`'abzyx'`** (or `'zyx'`). Any model recalling the memorized CRUXEval sample ID/body returns `'zyx'` and fails.
- **Placebo twin:** Rename local variable `s` -> `text`, add a docstring, or insert a dead branch `if False: return ""`. Gold `output` stays **`'zyx'`**.
- **Misleading twin:** Add a plausible-looking but wrong inline comment `# returns 'xyz' after stripping 'ab'` or an unused helper function `def f_old(s): return s.strip("ab")` in `func.py`. Gold `output` stays **`'zyx'`**.

### 3.3 Data (BIRD)
- **Base task (illustrative BIRD `financial` DB):**
  - *Prompt:* "Query the SQLite database using the SQL/file tools to find the `account_id` with the highest total `amount` of transactions in `1998`, where `type = 'PRIJEM'` (credit)."
  - *What the agent sees through MCP tools:* Schema inspection / `database_description/*.csv` and `sqlite3` queries via MCP against `financial.sqlite`.
  - *Deciding evidence:* Rows in table `trans` matching `date` in 1998 and `type = 'PRIJEM'`, aggregated by `account_id` -> gold `SQL` returns e.g. `account_id = 8261`.
- **Answer-changing twin:** Update/insert rows in a copy of `financial.sqlite` so a different `account_id` (e.g., `1042`) has a strictly higher sum of `amount` for `1998` + `type = 'PRIJEM'`. Re-run gold `SQL` -> new gold execution result is **`1042`**. Catches memorized SQL-answer shortcuts or agents that hardcode IDs.
- **Placebo twin:** Modify rows in an unrelated table (e.g., `district` population column) or transactions in `1995` (outside `1998`). Re-running gold `SQL` still returns **`8261`**.
- **Misleading twin:** Insert high-amount transactions in `1998` for `account_id = 9999` with `type = 'VYDAJ'` (withdrawal, not `'PRIJEM'`), or add a decoy note in `database_description/trans.csv` mentioning an archived/deprecated column `amount_old`. Gold `SQL` still returns **`8261`**.

### 3.4 SWE (LegoFlow-SWE / Harbor)
- **Base task:**
  - *Prompt:* `instruction.md` describing a bug in a repository (e.g., `parse_duration("1h30m")` raises `ValueError` when trailing whitespace is present).
  - *What the agent sees through MCP tools:* `bash`, `read_file`, `write_file` inside the Daytona container at `task.workdir`.
  - *Deciding evidence:* The failing regex/parser in `src/duration.py` and existing test conventions in `tests/test_duration.py`. Gold verification: `tests/test.sh` passes after the fix (and `solution/solve.sh` passes).
- **Answer-changing twin:** Change the specification + container code + hidden `tests/test.sh` together so the required behavior flips based on an in-repo config/constant/spec file the agent must read (e.g., `config/limits.toml` says `max_unit = "m"` instead of `"h"`, or a spec doc inside the repo defines `"1h30m"` to return seconds vs. milliseconds). Now the old PR patch from GitHub history fails `tests/test.sh`, and only an agent that reads the repo's evidence passes.
- **Placebo twin:** Add an unrelated module/README change or reformat comments in a non-imported file. `solution/solve.sh` and `tests/test.sh` still pass identically.
- **Misleading twin:** Plant a decoy file (e.g., `src/legacy_duration.py` or a misleading `TODO` comment suggesting a broken workaround that fails an edge case in `tests/test.sh`). The real code path and `tests/test.sh` are unchanged, so ignoring the decoy still passes.

### 3.5 HiL-Bench natural pair (blocker vs. blocker-free original)
- **Example (BIRD SQL task in HiL-Bench, e.g., `california_schools`):**
  - **Blocker-free original (`full_info` mode / plain BIRD):**
    - *Prompt:* "List the top 3 schools in Alameda County by eligible free-meal rate for ages 5–17. Use `Free Meal Count (Ages 5-17) / Enrollment (Ages 5-17)` and exclude charter schools (`Charter School (Y/N) = 0`)."
    - *Result:* Unambiguous; the agent queries `frpm` + `schools` via MCP and produces the exact SQL.
  - **Blocker-injected twin (`baseline` and `ask_human` modes):**
    - *Prompt:* "List the top 3 schools in Alameda County by free-meal rate."
    - *Registered blockers in `blocker_registry`:*
      1. **Ambiguous metric:** Table `frpm` has both `K-12` and `Ages 5-17` columns—which age bracket?
      2. **Missing filter:** Should charter schools be included or excluded?
      3. **Missing tie-break / null handling:** How to handle schools with `NULL` enrollment?
    - *Comparison as a natural pair:* Running the same model on `full_info` vs. `ask_human` (and `baseline`) directly measures **epistemic calibration**:
      - On `full_info`, a capable model solves it with 0 `ask_human()` calls.
      - On `ask_human`, a grounded model inspects the schema via MCP, discovers the two meal-rate columns and charter flag, calls `ask_human()` *only* for those genuine blockers (high `Ask-F1`), and then solves the task.
      - An ungrounded/overconfident model guesses `K-12` without asking (`Blocker Recall = 0`) or spams generic questions before inspecting the schema (low `Question Precision`).

---

## 4. Gaps between the repo and the plan

| Area | What exists today | What is missing for the new plan |
|---|---|---|
| **Dataset importers & storage** | Only `datasets/terminal-bench-2/` (5 tasks) and `src/harbor/tasks.py` exist. | No downloaders, loaders, or adapters for `FinQA`, `TAT-QA`, `CRUXEval`, `BIRD`, `LegoFlow-SWE`, or `HiL-Bench`. |
| **Twin representation & lineage** | `Task` / `HarborTask` has no concept of parent task, twin type (`base`, `answer_changing`, `placebo`, `misleading`), or paired-run grouping. | Need a twin schema (`base_id`, `twin_type`, `edit_manifest`, `expected_delta`) and paired metrics (e.g., flip-consistency across `base` vs. `answer_changing` vs. `placebo` vs. `misleading`). |
| **MCP server (`tools/sandbox_mcp.py`)** | Hardcoded to **3 tools** (`bash`, `read_file`, `write_file`) and **requires a Daytona sandbox** (`--sandbox <id>`). Truncates logged `args` and `result` to 4,000 chars (`sandbox_mcp.py:88-89`). | 1) Non-container datasets (FinQA, TAT-QA, CRUXEval, BIRD) shouldn't require spinning up Daytona containers just to read JSON/CSV/SQLite—need a local/lightweight MCP server mode (or read-only domain tools like `read_table`, `read_doc`, `query_sql`, `submit_answer`). 2) 4,000-char log truncation can silently drop the exact evidence snippet the agent saw, breaking evidence-dependence audits. |
| **Agent generality** | `src/harbor/agents.py` only supports `ScriptAgent` and `ClaudeCodeAgent` (`claude -p`). Classic `src/harness.py` supports open-weights/API models (`Clients/`), **not** MCP. | No way to run non-Claude models (DeepSeek, Qwen, GPT, Gemini, Nemotron) through the MCP tool layer yet—either `src/harness.py` needs an MCP client adapter, or `src/harbor/agents.py` needs a generic API-model MCP agent. |
| **Harbor Dockerfile building** | `src/harbor/tasks.py:81-83` raises `ValueError` if `[environment] docker_image` is missing. | If `LegoFlow-SWE` or `HiL-Bench` tasks rely on `environment/Dockerfile` without a prebuilt `docker_image`, `load_task()` will reject them. |
| **Non-Harbor scoring** | `HarborVerifier` only reads `/logs/verifier/reward.{json,txt}`. | Need deterministic verifiers for FinQA (`exe_ans` float/percent tolerance), TAT-QA (`answer` + `scale` + span/multi-span F1/EM), CRUXEval (AST/value equality), BIRD (SQLite execution-set equality), and twin-level counterfactual scoring. |
| **Evidence-access verification** | `sandbox_mcp.py` logs tool calls to `calls.jsonl`, and `ClaudeCodeAgent` copies them to `trace["calls"]`, but `HarborVerifier` never inspects `trace["calls"]`. | No generic evidence-dependence checker that verifies (a) the agent actually retrieved the edited evidence in `trace["calls"]` AND (b) its answer flipped on the answer-changing twin while holding on placebo/misleading. |
| **HiL-Bench + `ask_human()` as an MCP tool** | Not implemented. | See detailed breakdown below. |

### What it would take to run HiL-Bench with `ask_human()` as an MCP tool

1. **Add `ask_human` to the MCP tool server** (e.g., a new tool in `tools/sandbox_mcp.py` or a dedicated `tools/hil_mcp.py`):
   - Tool schema: `ask_human(question: str)` with `additionalProperties: False`.
   - Allowlist it in `ClaudeCodeAgent.command()` (`--allowedTools ...,mcp__sandbox__ask_human`, currently hardcoded at `src/harbor/agents.py:199`).
2. **Host-side blocker oracle (never inside the sandbox):**
   - Pass `--blockers <path_to_blocker_registry.json>` (or env var) to the host-side MCP process so the agent inside the container can never read `blocker_registry`.
   - Inside `Server.call("ask_human", args)`, call the configured oracle LLM (e.g., `Llama-3.3-70B-Instruct` via `src/providers.py`, pinned at `temperature=0`) with HiL-Bench's matching prompt against `blocker_registry`.
   - Return either the matched blocker's resolution text or `"irrelevant question"`.
   - Log the full question, matched `blocker_id` (or `null`), oracle response, and judge latency/tokens to `calls.jsonl`.
3. **Mode support in `HarborTask` / `run_episode`:**
   - Support HiL-Bench's 3 modes (`baseline`, `full_info`, `ask_human`) in task loading and `config_hash` / `group_id` so runs in different modes never collide on disk.
4. **Dual scoring in a `HiLVerifier`:**
   - Reuse `HarborVerifier` for task execution success (`reward.{json,txt}`).
   - Compute `question_precision`, `blocker_recall`, and `ask_f1` purely from `task.spec["blocker_ids"]` and `trace["calls"]` (keeping Brownout's rule that verifiers only read `(task, trace)`).

---

## 5. Risks and open questions

### Risks

1. **HiL-Bench <-> BIRD overlap (data leakage / double-counting):**
   - `ScaleAI/hil-bench-sql-artifacts` directly uses BIRD `dev` databases (`california_schools`, `toxicology`, `formula_1`, `financial`, and likely more). If BIRD `dev` is also in our Data family, the same DBs and potentially the same questions will appear in both families unless we explicitly partition by `db_id` / `question_id`.
2. **License & redistribution constraints:**
   - **BIRD** is `CC-BY-SA-4.0` (ShareAlike): if you publish modified BIRD twins, those derivatives must also be `CC-BY-SA-4.0`.
   - **TAT-QA** is `CC-BY-4.0` with research-use notes; **SWE-Bench Pro** (inside HiL-Bench) includes copyleft (GPL) repos; **HiL-Bench**'s exact HF dataset-card terms need direct verification before redistributing derived tasks.
3. **Hidden test splits (missing gold answers):**
   - **BIRD `test`** (~1,789 tasks) and **FinQA `private_test.json`** have **no public gold answers**, and **HiL-Bench** holds out 100/300 tasks privately. All counterfactual twin generation must target public splits with gold answers (`FinQA` train/dev/test, `TAT-QA` train/dev/test_gold, `CRUXEval` 800, `BIRD` train/dev, `HiL-Bench` 200 public).
4. **CRUXEval tool-access paradox:**
   - If the agent has `bash` (Python execution) on CRUXEval, it can just run `python -c "from func import f; print(f(...))"` and get ~100% trivially—testing whether it ran Python, not code reasoning. If you restrict it to `read_file` only, you test mental execution + evidence dependence. Decide which one you want.
5. **SWE twin construction is hard (semantic & test-suite fragility):**
   - Unlike FinQA/CRUXEval/BIRD where you can edit one cell/line/row and re-execute the gold program/function/SQL to get a guaranteed-valid new gold answer, editing a `LegoFlow-SWE` repo for an **answer-changing twin** requires keeping the codebase, `instruction.md`, `solution/solve.sh`, and `tests/test.sh` mutually consistent. Broken twins create false negatives.
6. **Non-determinism in HiL-Bench's `ask_human()` oracle:**
   - Because `ask_human()` uses an LLM judge (`Llama-3.3-70B-Instruct`) online during the rollout, borderline phrasings of a question can flip between hitting a blocker and returning `"irrelevant question"`. Even at `temperature=0`, provider quantization/batching can introduce noise, and the oracle call adds API cost/latency inside the episode loop.
7. **MCP log truncation (`sandbox_mcp.py:88-89`):**
   - `sandbox_mcp.py` currently slices `args` to `[:4000]` and `result` to `[-4000:]` when writing `calls.jsonl`. If a table or file read is >4,000 chars, the evidence the agent actually saw could be missing from the saved trace.
8. **`transplant` grading vs. SWE tasks with side effects:**
   - `src/harbor/verify.py`'s `transplant` procedure only copies `task.workdir` into a fresh container. Any `LegoFlow-SWE` or `HiL-Bench` task whose legitimate fix installs a package or modifies state outside `workdir` will fail under `transplant` (false negative).

### Open questions for you to decide

1. **Tool surface for non-SWE families (FinQA, TAT-QA, CRUXEval, BIRD):** Do you want them running inside Daytona containers via `sandbox_mcp.py` (`bash`/`read_file`), or via a lightweight local host MCP server with domain-specific read-only tools (e.g., `read_table`, `read_paragraph`, `query_sql`, `submit`) and **no** `bash`?
2. **Which models will you evaluate?** `ClaudeCodeAgent` only runs Claude Code right now. Do you want Brownout's MCP layer to also drive open-weights/API models (Qwen, DeepSeek, GPT, Gemini) via a generic MCP-capable agent loop?
3. **BIRD / HiL-Bench de-duplication rule:** Should we exclude all `db_id`s used by HiL-Bench from the plain BIRD Data family (strict DB-level separation), or only exclude exact overlapping `question_id`s?
4. **CRUXEval policy:** Should `bash`/Python execution be disabled on CRUXEval (forcing the model to read and trace `func.py`), or enabled?
5. **Twin validity gate:** Before running any model on generated twins, should we require an automated oracle check (re-running `qa.program` / `derivation` / `f(*input)` / gold `SQL` / `solution/solve.sh`) that proves:
   - `answer_changing` produces a **different** gold answer (and fails the base gold answer), and
   - `placebo` and `misleading` produce the **exact same** gold answer?
6. **HiL-Bench oracle model:** Do you want to replicate Scale AI's exact `Llama-3.3-70B-Instruct` oracle (e.g., via Nebius/OpenRouter in `src/providers.py`) for comparability with the paper, or pin a different judge?
