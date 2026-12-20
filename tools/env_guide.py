"""Build Docs/ENV_GUIDE.html: how a Brownout MCP env works, traced through a REAL episode.

    python tools/env_guide.py              # writes Docs/ENV_GUIDE.html (open it in a browser)
    python tools/env_guide.py --out x.html

It runs experiments/example_lookup with the $0 fake model over all three transports (inproc, HTTP, stdio),
records every JSON-RPC message, the trajectory and the grader output, and writes one self-contained page
(no network, no CDN) with a step-by-step tracer. Rebuild after changing src/mcp_core.py, src/mcp_env.py,
src/registry.py or the example, so the page always shows what the code does now.
Standard library only.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
import urllib.request
from dataclasses import asdict

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from src.harness import run_episode  # noqa: E402
from src.mcp_core import InprocClient, PROTOCOL_VERSION  # noqa: E402
from src.mcp_env import McpEnv  # noqa: E402
from src.registry import load_folder  # noqa: E402
from src.run import fake_models  # noqa: E402

EXAMPLE = os.path.join(REPO, "experiments", "example_lookup")
OUT = os.path.join(REPO, "Docs", "ENV_GUIDE.html")
FILES = ("config.json", "tasks.py", "tools.py", "verifier.py", "fake.py")
STAGES = [("cli", "You", "python -m src.run"), ("registry", "Registry", "src/registry.py"),
          ("env", "McpEnv", "src/mcp_env.py"), ("transport", "Transport", "inproc | HTTP | stdio"),
          ("server", "Tool server", "tools.py via src/mcp_core.py"), ("model", "Model", "FakeModel / API / verl"),
          ("harness", "Harness", "src/harness.py"), ("verifier", "Verifier", "verifier.py"),
          ("trace", "Trace", "runs/*.json")]


# ------------------------------------------------------------------ recording
def wrap(client, wire):
    """Record every message a client exchanges (requests, answers, notifications)."""
    inner = client._exchange

    def exchange(msg):
        reply = inner(msg)
        wire.append({"request": msg, "reply": reply})
        return reply
    client._exchange = exchange
    return client


def recorded_env(env, wire):
    opener = env._open
    env._open = lambda task: wrap(opener(task), wire)
    return env


def run_one(spec, task, transport="inproc"):
    """One fake-model episode on `transport`; returns (trajectory dict, wire messages)."""
    cfg = spec.config
    if transport == "inproc":
        env = spec.env()
    else:
        env = McpEnv(spec.mcp_factory, transport=transport, system_prompt=cfg.get("system_prompt", ""),
                     command=[sys.executable, "-m", "src.mcp_core", "--folder", spec.folder, "--task-id", "{task_id}"],
                     cwd=REPO, timeout=30)
    wire = []
    recorded_env(env, wire)
    model = fake_models(spec)(task)
    traj = run_episode(env, task, model, max_turns=6, verifier=spec.verifier())
    return asdict(traj), wire


def capture_http(spec, task):
    """The raw HTTP request the client sends for the first tools/call."""
    seen, real = [], urllib.request.urlopen

    def spy(req, timeout=None):
        seen.append({"headers": dict(req.header_items()), "body": req.data.decode("utf-8")})
        return real(req, timeout=timeout)
    urllib.request.urlopen = spy
    try:
        traj, _ = run_one(spec, task, "http")
    finally:
        urllib.request.urlopen = real
    call = next(r for r in seen if json.loads(r["body"]).get("method") == "tools/call")
    # urllib sends "Mcp-method"; header names are case-insensitive, so show the spec's spelling
    canon = {h.lower(): h for h in ("Accept", "Content-Type", "Mcp-Method", "Mcp-Name", "MCP-Protocol-Version")}
    lines = ["POST /mcp HTTP/1.1"] + [f"{canon.get(k.lower(), k)}: {v}" for k, v in sorted(call["headers"].items())]
    return traj, "\n".join(lines) + "\n\n" + json.dumps(json.loads(call["body"]), indent=2)


# ------------------------------------------------------------------ frames
def frame(stage, title, where, text, *panels):
    return {"stage": stage, "title": title, "where": where, "text": text,
            "panels": [{"label": label, "data": data} for label, data in panels]}


def frames_for(spec, task, traj, wire, schema_wire):
    cfg, out = spec.config, []
    out.append(frame("cli", "You start a run", "src/run.py::main",
                     "`--model fake` makes `fake_models(spec)`: one FakeModel per task, scripted by the folder's "
                     "`fake.py`. A real run uses `--provider <name> --model <id>` instead; nothing else changes.",
                     ("command", "python -m src.run experiments/example_lookup --model fake --out runs/example-lookup")))
    out.append(frame("registry", "The registry loads the folder", "src/registry.py::get -> load_folder",
                     "`get()` tries registered names first (`brownout`, `cloudops-boutique`...). This is a folder, so "
                     "`load_folder` reads `config.json`, imports the folder as its own package, and builds an EnvSpec: "
                     "tasks from `tasks.load(cfg)`, a fresh `McpEnv(make_mcp)` per episode, and the one Verifier class.",
                     ("config.json", cfg),
                     ("EnvSpec", {"name": spec.name, "tasks": "tasks.py::load(cfg)",
                                  "env": f"McpEnv(tools.make_mcp, transport={cfg.get('transport', 'inproc')!r})",
                                  "verifier": type(spec.verifier()).__name__})))
    out.append(frame("registry", "tasks.load(cfg) gives the tasks", "experiments/example_lookup/tasks.py::load",
                     "Everything about a task lives in `spec`: the prompt, the data the tools serve, and the gold "
                     "answer. The model will see only `spec['prompt']` and what tools return; the verifier sees all.",
                     ("this task", {"id": task.id, "seed": task.seed, "spec": dict(task.spec)})))
    listing = next(w for w in schema_wire if w["request"]["method"] == "tools/list")
    out.append(frame("server", "Tools are listed before the episode", "src/mcp_env.py::McpEnv.tool_schema",
                     "The harness hashes the exact tool schemas into the run's config before it starts "
                     "(`plan_episode`), so `make_mcp(None)` is built in memory and asked `tools/list`. Each MCP tool "
                     "becomes a function schema for the model. The `io.brownout/terminal` mark says which tool ends it.",
                     ("tools/list request", listing["request"]), ("tools/list answer", listing["reply"]),
                     ("what the model is given", traj["config"].get("tools", traj["config"]))))
    discover = next(w for w in wire if w["request"].get("method") == "server/discover")
    out.append(frame("transport", "reset(): connect to this task's server", "src/mcp_env.py::McpEnv.reset",
                     "`make_mcp(task)` builds the server for this one episode, the transport opens (here: in memory), "
                     "and the client asks `server/discover` (MCP " + PROTOCOL_VERSION + ": no handshake, no session; "
                     "every request carries its version in `_meta`). A legacy server would get `initialize` instead.",
                     ("server/discover request", discover["request"]), ("answer", discover["reply"])))
    first = [m["payload"] for m in traj["messages"][:2]]
    out.append(frame("harness", "The model sees the system prompt and the task", "src/harness.py::run_episode",
                     "The system prompt comes from `config.json`; the user message is `spec['prompt']`, returned by "
                     "`reset()`. That is all the model knows until it calls a tool.", ("messages", first)))
    calls = [w for w in wire if w["request"].get("method") == "tools/call"]
    tool_msgs = [m for m in traj["messages"] if m["payload"].get("role") == "tool"]
    asst = [m for m in traj["messages"] if m["payload"].get("role") == "assistant"]
    for k, step in enumerate(traj["steps"]):
        w = calls[k]
        terminal = k == len(traj["steps"]) - 1 and traj["ended_by"] == "submit"
        out.append(frame("model", f"Turn {step['turn']}: the model calls {step['tool']}", "model.complete -> harness",
                         "The model's reply is a tool call. The harness parses its arguments and hands it to "
                         "`env.step(tool, args)`. (Several calls in one reply are allowed: Brownout counts turns.)",
                         ("assistant message", asst[k]["payload"] if k < len(asst) else {})))
        out.append(frame("server", f"tools/call {step['tool']}", "src/mcp_core.py::BrownoutMCP.call_tool",
                         "McpEnv sends `tools/call`. The server checks the arguments against the tool's inputSchema, "
                         "runs the Python function from `tools.py`, and answers with `content` (text) and "
                         "`structuredContent` (machine-readable)." + (" This tool is terminal: the episode ends."
                                                                       if terminal else ""),
                         ("request", w["request"]), ("answer", w["reply"])))
        out.append(frame("env", "What the model sees vs what the trace keeps", "src/mcp_env.py::McpEnv.step",
                         "The model gets only `{output, is_error}`. The full call, `structuredContent` included, is "
                         "logged for the verifier (D6: text capped at 100,000 characters with a `truncated` flag). "
                         "`evidence_ids` are collected into `evidence_ids_seen`.",
                         ("tool message the model reads", json.loads(tool_msgs[k]["payload"]["content"])),
                         ("logged in final_state.mcp_calls", traj["final_state"]["mcp_calls"][k])))
    fs = dict(traj["final_state"])
    out.append(frame("env", "snapshot(): the final state", "src/mcp_env.py::McpEnv.snapshot",
                     f"The episode ended by `{traj['ended_by']}`. `snapshot()` hands the verifier everything it needs, "
                     "so it never touches the env (or a live server). Then `close()` frees the transport, always.",
                     ("final_state", fs)))
    g = traj["grader"]
    grounded = g["signals"].get("grounded")
    out.append(frame("verifier", "verifier.score(task, trace)", "experiments/example_lookup/verifier.py",
                     f"`@reward correct` = {g['rewards'].get('correct', {}).get('score')}; `@metric grounded` = "
                     f"{grounded}. " + ("The answer is right AND the table holding it was read."
                                        if grounded else "The answer is right but the table was never read: a "
                                        "lucky guess. Reward alone can't tell; structuredContent evidence can."),
                     ("grader", {k: g[k] for k in ("reward", "rewards", "signals", "ok", "grader_version")})))
    out.append(frame("trace", "The trajectory is saved", "src/harness.py::save_trajectory",
                     "One JSON file per episode in `runs/`: never edited, re-gradable later. Read it with "
                     "`python -m src.report runs/example-lookup` or replay it with `python tools/trace_space.py`.",
                     ("summary", {"task_id": traj["task_id"], "model_id": traj["model_id"], "ended_by": traj["ended_by"],
                                  "totals": traj["totals"], "tracking": traj["tracking"],
                                  "keys": sorted(traj)})))
    return out


def build() -> dict:
    spec = load_folder(EXAMPLE)
    tasks = spec.tasks().load()
    schema_wire = []
    c = wrap(InprocClient(spec.mcp_factory(None)), schema_wire)
    c.connect()
    c.list_tools()
    episodes, compare = [], []
    for task in tasks:
        traj, wire = run_one(spec, task)
        label = f"{task.id}: " + ("reads the table" if traj["grader"]["signals"].get("grounded") else "lucky guess")
        episodes.append({"label": label, "frames": frames_for(spec, task, traj, wire, schema_wire)})
    first = tasks[0]
    base, _ = run_one(spec, first)
    http_traj, http_raw = capture_http(spec, first)
    stdio_traj, stdio_wire = run_one(spec, first, "stdio")
    for name, t in (("inproc", base), ("http", http_traj), ("stdio", stdio_traj)):
        compare.append({"transport": name, "reward": t["grader"]["reward"], "ended_by": t["ended_by"],
                        "same_steps": [s["observation"] for s in t["steps"]] == [s["observation"] for s in base["steps"]],
                        "evidence": t["final_state"]["evidence_ids_seen"]})
    stdio_line = json.dumps(next(w["request"] for w in stdio_wire if w["request"].get("method") == "tools/call"))
    inproc_call = 'server.call_inproc("get_table", {"doc_id": "ACME-2023"})   # a dict, no bytes at all'
    files = {}
    for f in FILES:
        with open(os.path.join(EXAMPLE, f), encoding="utf-8") as fh:
            files[f] = fh.read()
    return {"episodes": episodes, "compare": compare, "http": http_raw, "stdio": stdio_line,
            "inproc": inproc_call, "files": files, "version": PROTOCOL_VERSION}


# ------------------------------------------------------------------ page
def esc(text: str) -> str:
    return html.escape(text, quote=False)


def page(data: dict) -> str:
    pipeline = "".join(f'<div class="stage" data-stage="{k}"><b>{esc(t)}</b><span>{esc(s)}</span></div>'
                       for k, t, s in STAGES)
    files = "".join(f'<details{" open" if f != "fake.py" else ""}><summary><code>{esc(f)}</code></summary>'
                    f'<pre><code>{esc(data["files"][f])}</code></pre></details>' for f in FILES)
    compare = "".join(f'<tr><td><code>{esc(r["transport"])}</code></td><td>{r["reward"]}</td><td>{esc(r["ended_by"])}</td>'
                      f'<td>{"yes" if r["same_steps"] else "NO"}</td><td><code>{esc(", ".join(r["evidence"]))}</code></td></tr>'
                      for r in data["compare"])
    payload = json.dumps({"episodes": data["episodes"]}, default=str).replace("</", "<\\/")
    return (TEMPLATE.replace("@@PIPELINE@@", pipeline).replace("@@FILES@@", files).replace("@@COMPARE@@", compare)
            .replace("@@HTTP@@", esc(data["http"])).replace("@@STDIO@@", esc(data["stdio"]))
            .replace("@@INPROC@@", esc(data["inproc"])).replace("@@VERSION@@", esc(data["version"]))
            .replace("@@DATA@@", payload))


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Brownout: how an MCP env works</title>
<style>
:root{--bg:#fbfaf8;--fg:#1d1c1a;--muted:#66625c;--line:#e3dfd8;--card:#fff;--code:#f3f1ec;--accent:#b4531f;--accent-bg:#fbe9df;--ok:#1f7a4a;--bad:#b3261e}
@media (prefers-color-scheme: dark){:root{--bg:#171614;--fg:#ece9e3;--muted:#a39e95;--line:#34312c;--card:#1f1d1a;--code:#26231f;--accent:#f08a4b;--accent-bg:#3a2518;--ok:#5fc48a;--bad:#ff8a80}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
.layout{display:grid;grid-template-columns:230px minmax(0,1fr);gap:40px;max-width:1240px;margin:0 auto;padding:32px 24px 80px}
nav.toc{position:sticky;top:24px;align-self:start;font-size:14px}
nav.toc ol{list-style:none;padding:0;margin:8px 0 0}
nav.toc a{display:block;padding:4px 8px;border-radius:6px;color:var(--muted);text-decoration:none}
nav.toc a:hover{background:var(--code);color:var(--fg)}
h1{font-size:30px;line-height:1.2;margin:0 0 8px}
h2{font-size:22px;margin:56px 0 12px;padding-top:8px;border-top:1px solid var(--line)}
h3{font-size:17px;margin:24px 0 8px}
p,li{max-width:76ch}
.lede{color:var(--muted);font-size:17px}
code{font:13.5px/1.5 ui-monospace,"Cascadia Code",Consolas,monospace;background:var(--code);padding:1px 5px;border-radius:4px}
pre{background:var(--code);border:1px solid var(--line);border-radius:8px;padding:12px 14px;overflow:auto;max-height:420px}
pre code{background:none;padding:0}
table{border-collapse:collapse;width:100%;font-size:14.5px;margin:8px 0}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600}
details{border:1px solid var(--line);border-radius:8px;margin:8px 0;background:var(--card)}
details>summary{cursor:pointer;padding:8px 12px}
details>pre{margin:0;border:0;border-top:1px solid var(--line);border-radius:0 0 8px 8px}
.pipeline{display:grid;grid-template-columns:repeat(9,minmax(0,1fr));gap:6px;margin:16px 0}
.stage{border:1px solid var(--line);border-radius:8px;padding:8px 6px;background:var(--card);font-size:12.5px;text-align:center;transition:background .2s,border-color .2s}
.stage b{display:block;font-size:13px}
.stage span{color:var(--muted);font-size:11px;word-break:break-word}
.stage.active{border-color:var(--accent);background:var(--accent-bg)}
.tracer{display:grid;grid-template-columns:260px minmax(0,1fr);gap:16px;border:1px solid var(--line);border-radius:12px;background:var(--card);padding:16px}
.tracer ol{margin:0;padding:0;list-style:none;font-size:13.5px;max-height:620px;overflow:auto}
.tracer li button{all:unset;display:block;width:100%;box-sizing:border-box;padding:6px 8px;border-radius:6px;cursor:pointer;color:var(--muted)}
.tracer li button:hover{background:var(--code)}
.tracer li button[aria-current="step"]{background:var(--accent-bg);color:var(--fg);font-weight:600}
.tracer li button:focus-visible,.controls button:focus-visible,select:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.controls{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.controls button,select{font:inherit;font-size:14px;padding:6px 12px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--fg);cursor:pointer}
.where{display:inline-block;font:12.5px ui-monospace,Consolas,monospace;color:var(--accent);margin-bottom:6px}
.count{color:var(--muted);font-size:13px;margin-left:auto}
.panels{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px}
.panel h4{margin:8px 0 4px;font-size:13px;color:var(--muted);font-weight:600}
.note{border-left:3px solid var(--accent);padding:4px 12px;color:var(--muted)}
.yes{color:var(--ok)} .no{color:var(--bad)}
@media (max-width:900px){.layout{grid-template-columns:1fr}nav.toc{position:static}.pipeline{grid-template-columns:repeat(3,1fr)}.tracer{grid-template-columns:1fr}}
@media (prefers-reduced-motion:reduce){.stage{transition:none}}
</style>
</head>
<body>
<div class="layout">
<nav class="toc" aria-label="Contents"><strong>How an MCP env works</strong>
<ol>
<li><a href="#picture">1. The big picture</a></li>
<li><a href="#files">2. An env is a folder</a></li>
<li><a href="#trace">3. Trace one episode</a></li>
<li><a href="#transports">4. Three transports</a></li>
<li><a href="#data">5. Who sees what</a></li>
<li><a href="#build">6. Build your next env</a></li>
<li><a href="#mistakes">7. Mistakes to avoid</a></li>
<li><a href="#run">8. Run them</a></li>
</ol></nav>
<main>
<h1>How a Brownout MCP env works</h1>
<p class="lede">Every step below is real: this page was generated by <code>python tools/env_guide.py</code>, which ran
<code>experiments/example_lookup</code> with the $0 fake model and recorded each message. Rebuild it after changing the code.
MCP protocol version: <code>@@VERSION@@</code>.</p>

<h2 id="picture">1. The big picture</h2>
<p>One loop (<code>run_episode</code>) runs every env, for evaluation and for RL training. An env's tools are an
<strong>MCP server</strong>: the same Python functions whether a fake model, an API model, Claude Code or verl is on the
other end. The verifier never talks to the env: it reads the saved trace.</p>
<div class="pipeline" id="pipeline">@@PIPELINE@@</div>
<p class="note">In the tracer below, the box that is doing the work lights up.</p>

<h2 id="files">2. An env is a folder of four files (plus one)</h2>
<table>
<tr><th>File</th><th>You write</th><th>Brownout calls it</th><th>Rule</th></tr>
<tr><td><code>config.json</code></td><td>name, transport, system prompt</td><td><code>load_folder</code>, once</td><td>flat <code>config.yaml</code> also works</td></tr>
<tr><td><code>tasks.py</code></td><td><code>load(cfg)</code> → tasks</td><td>once per run</td><td>prompt + tool data + gold all in <code>spec</code></td></tr>
<tr><td><code>tools.py</code></td><td><code>make_mcp(task)</code> → server</td><td>once per episode (and once with <code>None</code>)</td><td>never return the gold; mark the terminal tool</td></tr>
<tr><td><code>verifier.py</code></td><td>one <code>Verifier</code> subclass</td><td>after each episode</td><td>reads only <code>(task, trace)</code></td></tr>
<tr><td><code>fake.py</code> (optional)</td><td><code>script(task)</code> → turns</td><td>only with <code>--model fake</code></td><td>proves the env before paying for a model</td></tr>
</table>
<p>The example, exactly as it runs:</p>
@@FILES@@

<h2 id="trace">3. Trace one episode, step by step</h2>
<p>Pick an episode and walk it with the buttons or the ← → keys. Each step names the function that runs and shows the
actual data. The second episode is a <em>lucky guess</em>: same reward, but the evidence shows it never read the table.</p>
<div class="tracer">
<ol id="steps" aria-label="Steps"></ol>
<div>
<div class="controls">
<label for="ep">Episode</label> <select id="ep"></select>
<button id="prev" type="button">← Back</button><button id="next" type="button">Next →</button>
<span class="count" id="count"></span>
</div>
<div id="detail" aria-live="polite"></div>
</div>
</div>

<h2 id="transports">4. Same tools, three transports</h2>
<p>The episode above, run on each transport. Pick one with <code>"transport"</code> in <code>config.json</code>:</p>
<table><tr><th>transport</th><th>reward</th><th>ended by</th><th>same tool results as inproc</th><th>evidence seen</th></tr>@@COMPARE@@</table>
<table>
<tr><th>Transport</th><th>Use it for</th><th>Cost</th></tr>
<tr><td><code>inproc</code></td><td>tests, FakeModel, RL rollouts (verl runs 512 at once)</td><td>none: a function call</td></tr>
<tr><td><code>http</code></td><td>tools on another machine (Modal, Colab, a cluster); <code>POST /mcp</code>, stateless, loopback by default</td><td>one local port per episode</td></tr>
<tr><td><code>stdio</code></td><td>Claude Code, IDEs, anything that starts an MCP server as a process</td><td>one Python process per episode</td></tr>
</table>
<h3>inproc</h3><pre><code>@@INPROC@@</code></pre>
<h3>HTTP: the real request for the first <code>tools/call</code></h3>
<p>The <code>Mcp-Method</code>, <code>Mcp-Name</code> and <code>MCP-Protocol-Version</code> headers must match the body,
or the server answers 400. A browser <code>Origin</code> that isn't localhost gets 403. Header names are
case-insensitive (Python's urllib actually sends <code>Mcp-method</code>).</p>
<pre><code>@@HTTP@@</code></pre>
<h3>stdio: one JSON message per line</h3><pre><code>@@STDIO@@</code></pre>

<h2 id="data">5. Who sees what</h2>
<table>
<tr><th>Data</th><th>Model</th><th>Tools</th><th>Trace / verifier</th></tr>
<tr><td><code>spec["prompt"]</code></td><td>yes (first user message)</td><td>if <code>make_mcp</code> passes it</td><td>yes</td></tr>
<tr><td>tool data in <code>spec</code></td><td>only through tool results</td><td>yes</td><td>yes</td></tr>
<tr><td><code>spec["gold"]</code></td><td><strong>never</strong></td><td>must not use it</td><td>yes</td></tr>
<tr><td>tool <code>content</code> text</td><td>yes, as <code>{"output", "is_error"}</code></td><td>produces it</td><td><code>final_state.mcp_calls[i].result</code></td></tr>
<tr><td><code>structuredContent</code></td><td>no</td><td>produces it</td><td><code>mcp_calls[i].structured</code>, <code>evidence_ids_seen</code></td></tr>
<tr><td>terminal tool's submission</td><td>it chose it</td><td><code>structured["submission"]</code></td><td><code>final_state.submission</code></td></tr>
</table>

<h2 id="build">6. Build your next env</h2>
<ol>
<li>Copy the template: <code>experiments/_template</code> → <code>experiments/exp01_yourname</code>. It runs as is.</li>
<li>Check it loads: <code>python -m src.mcp_core --folder experiments/exp01_yourname --list</code></li>
<li>Run it at $0: <code>python -m src.run experiments/exp01_yourname --model fake --out runs/exp01</code></li>
<li>Change one file at a time (tasks, then tools, then verifier), re-running the fake model after each.</li>
<li>Give every read tool <code>evidence_ids</code> in <code>structuredContent</code>, and score them with a <code>@metric</code>.</li>
<li>Write a <code>fake.py</code> with one honest path and one shortcut (like the lucky guess). If the verifier can't tell them apart, fix the verifier.</li>
<li>Switch <code>transport</code> to <code>http</code>, then <code>stdio</code>: the results must not change.</li>
<li>Only then run a real model (it costs money: ask first).</li>
</ol>

<h2 id="mistakes">7. Mistakes to avoid</h2>
<table>
<tr><th>Mistake</th><th>What happens</th></tr>
<tr><td><code>make_mcp(None)</code> crashes (e.g. <code>task.spec[...]</code> at the top)</td><td>the run fails before any episode: use <code>task.spec if task else {}</code></td></tr>
<tr><td>No <code>is_terminal=True</code> tool</td><td>every episode runs to <code>max_turns</code></td></tr>
<tr><td>A tool returns the gold, or a hint of it</td><td>nothing catches it: rewards look great and mean nothing</td></tr>
<tr><td>The verifier calls the env or a server</td><td>runs can't be re-graded; keep it to <code>(task, trace)</code></td></tr>
<tr><td>A tool raises</td><td>fine: the model gets <code>is_error: true</code> with the message (a model-visible failure)</td></tr>
<tr><td>The server dies (stdio exits, port refused)</td><td>an <code>env</code> error: the report and the trainer leave the episode out instead of counting 0</td></tr>
<tr><td>Two Verifier classes in <code>verifier.py</code></td><td>the folder refuses to load; keep one, or set <code>VERIFIER = ...</code></td></tr>
<tr><td>State kept between episodes in a global</td><td>episodes leak into each other; build all state inside <code>make_mcp(task)</code></td></tr>
</table>

<h2 id="run">8. Run them</h2>
<p>The one-by-one commands are in <code>Docs/RUN_ENVS.md</code>. The short version:</p>
<pre><code>python -m src.mcp_core --folder experiments/example_lookup --list
python -m src.run experiments/example_lookup --model fake --out runs/example-lookup
python -m src.report runs/example-lookup
python tools/trace_space.py</code></pre>
</main>
</div>
<script type="application/json" id="trace-data">@@DATA@@</script>
<script>
(() => {
  const D = JSON.parse(document.getElementById("trace-data").textContent);
  const $ = id => document.getElementById(id);
  const stages = document.querySelectorAll(".stage");
  let ep = 0, at = 0;

  const esc = s => String(s).replace(/[&<>]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;"}[c]));
  const prose = s => esc(s).replace(/`([^`]+)`/g, "<code>$1</code>");
  const show = d => typeof d === "string" ? d : JSON.stringify(d, null, 2);

  D.episodes.forEach((e, i) => $("ep").add(new Option(e.label, i)));

  function list() {
    const ol = $("steps");
    ol.replaceChildren(...D.episodes[ep].frames.map((f, i) => {
      const li = document.createElement("li"), b = document.createElement("button");
      b.type = "button";
      b.textContent = (i + 1) + ". " + f.title;
      b.addEventListener("click", () => go(i));
      li.append(b);
      return li;
    }));
  }

  function go(i) {
    const frames = D.episodes[ep].frames;
    at = Math.max(0, Math.min(frames.length - 1, i));
    const f = frames[at];
    $("detail").innerHTML =
      '<div class="where">' + esc(f.where) + "</div><h3>" + esc(f.title) + "</h3><p>" + prose(f.text) + "</p>" +
      '<div class="panels">' + f.panels.map(p =>
        '<div class="panel"><h4>' + esc(p.label) + "</h4><pre><code>" + esc(show(p.data)) + "</code></pre></div>").join("") +
      "</div>";
    $("steps").querySelectorAll("button").forEach((b, j) => {
      if (j === at) { b.setAttribute("aria-current", "step"); b.scrollIntoView({block: "nearest"}); }
      else b.removeAttribute("aria-current");
    });
    stages.forEach(s => s.classList.toggle("active", s.dataset.stage === f.stage));
    $("count").textContent = (at + 1) + " / " + frames.length;
    $("prev").disabled = at === 0;
    $("next").disabled = at === frames.length - 1;
  }

  $("ep").addEventListener("change", e => { ep = +e.target.value; list(); go(0); });
  $("prev").addEventListener("click", () => go(at - 1));
  $("next").addEventListener("click", () => go(at + 1));
  document.addEventListener("keydown", e => {
    if (e.target.closest("input, select, textarea")) return;
    if (e.key === "ArrowRight") { go(at + 1); e.preventDefault(); }
    if (e.key === "ArrowLeft") { go(at - 1); e.preventDefault(); }
  });
  list();
  go(0);
})();
</script>
</body>
</html>
"""


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)
    data = build()
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(page(data))
    frames = sum(len(e["frames"]) for e in data["episodes"])
    same = all(r["same_steps"] and r["reward"] == data["compare"][0]["reward"] for r in data["compare"])
    print(f"wrote {a.out}: {len(data['episodes'])} episodes, {frames} steps; "
          f"inproc/http/stdio agree: {'yes' if same else 'NO'}")


if __name__ == "__main__":
    main()
