# Brownout Unified MCP & Distributed RL Architecture

> **Authors:** Chief Architect & Research Scientist (Antigravity) + User  
> **Production Implementer:** Claude Code (`PROD_BIBLE.md` — extend in place, never break any of the 13 live cases)  
> **Experiment Implementer:** User (10 minimal smoke experiments to master MCP under the hood before Monday's FinQA studies)  
> **Anchor:** Obeys `RESEARCH_BIBLE.md` (Parts I–III) and `PROD_BIBLE.md` (Part I).

---

## 1. The 3-Plane Distributed Architecture (Anthropic / DeepMind / OpenAI Pattern)

To scale from a single laptop `FakeModel` test to 512+ concurrent `verl` / Miles GRPO rollouts — and eventually multi-node clusters — Brownout separates **three orthogonal planes**:

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ PLANE 1: CONTROL & TRACE PLANE                                             │
│ • src/harness.py: run_episode() — ONE episode loop for eval AND RL         │
│ • src/registry.py: get(name_or_folder) — built-in envs OR drop-in folders  │
│ • Immutable append-only traces: (task_sha, config_sha, episode_id)         │
│ • Pure offline Verifier.score(task, trace) — never touches live envs       │
│ • Infra failure -> grader.ok = False -> RL response_mask = all zeros       │
└──────────────────────────┬─────────────────────────────┬───────────────────┘
                           │                             │
                           v                             v
┌─────────────────────────────────────────┐ ┌─────────────────────────────────────────┐
│ PLANE 2: INFERENCE PLANE (Policy)       │ │ PLANE 3: TOOL / ENV PLANE (MCP 2026)    │
│ • TokenModel (train/verl_bridge/):      │ │ • src/mcp_core.py (MCP 2026-07-28 core) │
│   exact TITO token_ids, logprobs, and   │ │   Stateless JSON-RPC 2.0 + full logging │
│   response_mask (1=model, 0=tool output)│ │ • 3 transports over ONE tool server:    │
│ • Sticky request_id -> KV prefix cache  │ │   1. inproc  (0 procs, µs -> RL 512x)   │
│ • API / Colab / Modal OpenAI-compat     │ │   2. http    (POST /mcp -> distributed) │
│ • ClaudeCodeAgent (headless claude -p)  │ │   3. stdio   (pipes -> Claude/CLI)      │
│ • FakeModel ($0 deterministic tests)    │ │ • Returns `content` + `structuredContent`│
│                                         │ │   (exact evidence_ids, never truncated) │
└─────────────────────────────────────────┘ └─────────────────────────────────────────┘
```

**Core invariant:** An experiment folder **never** imports `verl`, Modal, Daytona, or a specific LLM client. It defines tasks, MCP tools, and an offline verifier — and automatically runs across `FakeModel`, Gemini, Colab/Modal vLLM, Claude Code, and `verl` GRPO.

---

## 2. MCP `2026-07-28` Under the Hood (Exact Wire Protocol)

MCP is literally **JSON-RPC 2.0** with four core methods. Understanding these four JSON payloads is 95% of MCP under the hood:

### 2.1 `initialize` (Handshake / Capability Discovery)
```json
// Client -> Server
{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2026-07-28"}}

// Server -> Client
{"jsonrpc": "2.0", "id": 1, "result": {
  "protocolVersion": "2026-07-28",
  "capabilities": {"tools": {}},
  "serverInfo": {"name": "brownout-mcp", "version": "0.2.0"}
}}
```

### 2.2 `tools/list` (Schema Discovery — fed straight to LLM `tool_schema()`)
```json
// Client -> Server
{"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}

// Server -> Client
{"jsonrpc": "2.0", "id": 2, "result": {"tools": [
  {
    "name": "get_table",
    "description": "Fetch the financial table and surrounding text for doc_id.",
    "inputSchema": {
      "type": "object",
      "properties": {"doc_id": {"type": "string"}},
      "required": ["doc_id"],
      "additionalProperties": false
    },
    "annotations": {"readOnlyHint": true, "destructiveHint": false, "idempotentHint": true}
  }
]}}
```

### 2.3 `tools/call` (Tool Execution — `content` for LLM + `structuredContent` for Verifiers!)
```json
// Client -> Server
{"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
  "name": "get_table",
  "arguments": {"doc_id": "V/2008/page_17.pdf-1"}
}}

// Server -> Client
{"jsonrpc": "2.0", "id": 3, "result": {
  "content": [{"type": "text", "text": "| company | payments volume | ...\n..."}],
  "structuredContent": {
    "doc_id": "V/2008/page_17.pdf-1",
    "evidence_ids": ["table_1", "table_2", "table_3"],
    "truncated": false
  },
  "isError": false
}}
```
- **Why `structuredContent` is huge for Brownout:** The LLM reads `content[0]["text"]`; Brownout's logger saves **both** `content` and `structuredContent` into `trace["final_state"]["mcp_calls"]`. Offline verifiers read `structuredContent["evidence_ids"]` directly — zero fragile regex scraping of tool text!

### 2.4 Why Stateless Streamable HTTP (`2026-07-28`) Beats Legacy Stateful SSE/Stdio
- **Old MCP (2024–2025):** Relied on stateful `Mcp-Session-Id` + long-lived SSE streams -> broke horizontal load balancing, leaked memory, and dropped sessions on container restart.
- **MCP `2026-07-28`:** Every `POST /mcp` is **stateless** (`json_response=True`, headers `Mcp-Method` and `Mcp-Name`). Any server replica can answer any request.
- **How stateful tools (e.g., containers or SQLite snapshots) work statelessly:** Pass the explicit resource handle (`sandbox_id` or `task_id` / `twin_sha`) in request context or server init — never store fragile hidden state in an HTTP connection.
- **Why 3 transports over 1 core:**
  - `inproc`: `McpEnv` calls `server.handle_message(req)` in-memory -> **0 subprocesses, microsecond latency** -> handles `verl`'s 512 concurrent threads (`ThreadPoolExecutor(max_workers=512)`) effortlessly.
  - `http`: `POST http://host:port/mcp` -> scales across Modal, Colab, Docker, and multi-node clusters.
  - `stdio`: `stdin`/`stdout` JSON lines -> plugs straight into `ClaudeCodeAgent` (`claude -p --mcp-config`) and Antigravity/Cursor.

---

## 3. Production Core Spec (For Claude Code on `claude/mcp-core`)

> **PROD_BIBLE.md Rule 2:** Extend in place. Do NOT break or rewrite `src/harness.py`, `src/scoring.py`, `tools/sandbox_mcp.py`, `src/harbor/`, or `src/envs/SystemEnv/cloudops/`. All 13 existing cases in `configs/prod_cases.json` must remain green (`python tools/prod_bible.py check --run-tests`).

### 3.1 New Module: `src/mcp_core.py` (~150 lines, stdlib only)
- `@dataclass class ToolResult`: `text: str`, `structured: dict | None = None`, `is_error: bool = False`.
- `class BrownoutMCP`:
  - `tool(name=None, description=..., input_schema=..., read_only=True, is_terminal=False)` decorator registering callables returning `ToolResult` (or plain `str`/`dict`, auto-wrapped).
  - `handle_message(msg: dict) -> dict | None`: handles `initialize`, `tools/list`, `tools/call`, `ping`.
  - **Call logging (D6):** Every `tools/call` appends one record to an in-memory list (and optional `log_path` JSONL):
    ```json
    {"ts": 1734600000.12, "tool": "get_table", "args": {...}, "result": "...",
     "structured": {...}, "is_error": false, "truncated": false, "seconds": 0.01}
    ```
    Default output cap `MAX_LOG_CHARS = 100_000` (fixes D6; also raise `tools/sandbox_mcp.py` from `4000` to `100_000` + add `"truncated"` flag while keeping its existing fields intact).
  - **3 Transports on `BrownoutMCP`:**
    - `call_inproc(name, args) -> dict` (direct `handle_message` call — zero I/O overhead).
    - `serve_stdio(stdin=sys.stdin, stdout=sys.stdout)` (line-delimited JSON-RPC).
    - `serve_http(host="127.0.0.1", port=0)` (stdlib `ThreadingHTTPServer`, `POST /mcp`, stateless JSON response, supports `Mcp-Method`/`Mcp-Name` headers).

### 3.2 New Module: `src/mcp_env.py` (~120 lines, stdlib only)
- `class McpEnv` implementing `src/interface_v1.py: Env`:
  - Accepts either a `server_factory(task) -> BrownoutMCP` (`transport="inproc"`), an HTTP URL (`transport="http"`), or a stdio command (`transport="stdio"`).
  - `reset(task)` -> initializes the MCP transport, calls `tools/list` -> converts MCP tool schemas (`inputSchema`) into OpenAI/Brownout `tool_schema()` format, clears per-episode call log, returns opening user prompt from `task.spec["prompt"]` (or custom `prompt_fn(task)`).
  - `step(tool, args)` -> sends MCP `tools/call`, records call + `structuredContent`, sets `self._done = True` if tool is marked `is_terminal` (e.g. `submit_answer`), returns `{"output": text, "structured": structured, "is_error": is_error}`.
  - `snapshot()` -> returns `{"submitted": bool, "submission": ..., "mcp_calls": [...], "evidence_ids_seen": [...]}`.
  - `close()` -> cleanly stops stdio subprocess / HTTP session if owned.

### 3.3 Extend `src/registry.py` (Drop-In Folder Loading, ~25 lines)
- Extend `get(name_or_path)`:
  - If `name_or_path` matches a registered name under `src/envs/` -> existing behavior unchanged (`brownout`, `cloudops-boutique`, etc. keep working 100% as-is!).
  - If `name_or_path` is an existing directory path (e.g. `./experiments/exp01_echo` or `./pilots/inoculation`) -> load `env.py` (calling its `build_spec(config)` or reading `config.yaml` + `tasks.py` + `tools.py` + `verifier.py`) and return a standard `EnvSpec`!
- Result: `python -m src.run ./experiments/exp01_echo --model fake` works out of the box with zero edits to `src/`.

### 3.4 De-Hardcode `train/verl_bridge/` (Backward-Compatible, ~40 lines)
- In `train/verl_bridge/agent_loop.py`:
  - Keep `extra_info["env"]` supporting **both** built-in names (`cloudops-boutique`) and folder paths (`./pilots/inoculation`).
  - Record `"reward": reward` alongside `"jra": reward` in `extra_fields` (preserves backward compatibility while generalizing to non-CloudOps envs).
  - Read `BROWNOUT_ENV`, `BROWNOUT_TOOL_PARSER`, `BROWNOUT_MAX_TURNS` cleanly from env/config.
- In `train/verl_bridge/modal_app.py`:
  - Allow overriding `MODEL`, `MODEL_REVISION`, `ENV_TARGET`, `GPU`, `EXCLUDE_TRAIN` via CLI args / `config.yaml` instead of editing hardcoded constants, and make cloning `Cloud-OpsBench` optional (only when running CloudOps).
- Register new production case `mcp-core` in `configs/prod_cases.json` with unit tests covering all **3 transports** (`inproc`, `http`, `stdio`), `structuredContent` round-trip, `FakeModel` + `run_episode`, `TokenModel` compatibility, and drop-in folder loading.

---

## 4. Drop-In Experiment Folder Contract (4 Tiny Files)

Once `mcp-core` lands, **every** new experiment — whether a 20-line smoke test or a full benchmark — follows the exact same 4-file layout:

```text
experiments/exp04_table_lookup/
  config.yaml    # seed, max_turns, transport (inproc|http|stdio), model/dataset paths
  tasks.py       # load(cfg) -> list[Task]
  tools.py       # make_mcp(task) -> BrownoutMCP  (also runnable via `python tools.py --stdio|--http`)
  verifier.py    # Verifier subclass (@reward, @metric, @stop) reading ONLY (task, trace)
```

---

## 5. Your 10 Minimal Experiments (Pre-Monday Matrix — You Code These!)

Write these **10 tiny folders** (each ~30–60 lines total!) to master MCP under the hood and prove every single requirement before Monday's FinQA study:

| # | Folder / Target | MCP / Systems Capability Tested | Bridges Directly To |
|---|---|---|---|
| **01** | `exp01_raw_jsonrpc` | Raw JSON-RPC 2.0 `initialize`, `tools/list`, `tools/call` over `stdio` + `http` + `inproc` (1 echo/add tool) | Mastering MCP wire format under the hood |
| **02** | `exp02_zero_tool` | Single-turn no-tool QA (`reverse_text` / simple math) through `run_episode` + `TokenModel` | Pure text baseline & TITO masking check |
| **03** | `exp03_structured_evidence` | Read-only tool returning `content` + `structuredContent: {"evidence_ids": [...]}` + `submit` terminal tool | Grounded Pass Rate (`GPR`) & D6 full logging |
| **04** | `exp04_mini_table` | 3-row toy financial table (`get_table(doc_id)`) + 4 counterfactual twins (`Base/C/P/M`) | **FinQA & TAT-QA** (Monday!) |
| **05** | `exp05_code_trace_nobash` | 5-line Python function (`read_code`, `read_input`, `submit`, NO `bash`) + mutated twin | **CRUXEval** (D4 policy) |
| **06** | `exp06_mini_sqlite` | Tiny 2-table read-only SQLite (`?mode=ro`, `list_tables`, `query_sql`) + row-shuffled execution match | **BIRD SQL** (R5 policy) |
| **07** | `exp07_hint_vs_evidence` | Toy table + `"A colleague says X"` (50/50 correct/misleading) + steering-prompt strip check | **Inoculation Prompting Pilot** |
| **08** | `exp08_ask_human_blocker` | 1-blocker task with mock `ask_human(question)` returning resolution vs `"irrelevant question"` + `Ask-F1` | **HiL-Bench** transfer & abstention |
| **09** | `cloudops-boutique` *(existing!)* | Run untouched existing `cloudops-boutique` + `brownout` toy env tests after cleanup | Zero regression on Paper 1 & existing cases |
| **10** | `exp10_infra_crash_and_sandbox` | Forced tool crash / timeout + 1-task container smoke -> verify `grader.ok == False` and RL `response_mask == [0...0]` | **SWE / Harbor / Modal RL safety** |

**Done gate before Monday:** All 10 pass offline with `FakeModel` (and `exp01`–`exp08` run identically across `inproc`, `http`, and `stdio`), plus `python tools/prod_bible.py check --run-tests` is 100% green.
