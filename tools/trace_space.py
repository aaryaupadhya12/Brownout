"""Trace space: replay a saved Brownout episode slowly, in 3D, to see how it works step by step.

    python tools/trace_space.py                          # pick any run under runs/ in the page
    python tools/trace_space.py runs/harbor/x/y.json     # open straight onto one episode
    python tools/trace_space.py --port 8766 --no-open

This is not live: it re-plays a finished trajectory from runs/ (read-only; runs are records). Time runs into the
screen. Five lanes side by side: Task (prompt, nudges), Model (each decision), Tools (each call it makes),
Environment (what came back) and Verifier (tests, grader, reward). Each event is a block whose height grows
with how long it took; red blocks are errors. A packet travels the path the episode took, model -> tool ->
environment -> model ... -> verifier, at a pace you set, and the camera follows it. Click a block to read the
full command or output.

Reads both trace formats: Harbor runs (calls[] of tool/args/result/is_error/seconds, agent{}, final_state.verify,
grader) and harness trajectories (messages[] of Events, steps[], calls[] of model calls, grader.rewards).
Harbor runs do not record the model's own messages, so their Model blocks are the gaps between tool calls.

The server binds 127.0.0.1, refuses non-local Host headers, and serves only .json files under the runs folder.
Standard library only; the 3D view is drawn on a plain canvas.
"""

import argparse
import json
import os
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8766
LANES = ["Task", "Model", "Tools", "Environment", "Verifier"]
TASK, MODEL, TOOLS, ENV, VERIFIER = range(5)
MAX_TEXT = 20_000
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


def runs_root(root=ROOT):
    """runs/ of this checkout, or of the main checkout when this is a git worktree (runs/ is git-ignored)."""
    here = os.path.join(root, "runs")
    if os.path.isdir(here):
        return here
    try:
        common = subprocess.run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, timeout=10).stdout.strip()
        main = os.path.join(os.path.dirname(common), "runs")
        if common and os.path.isdir(main):
            return main
    except (OSError, subprocess.SubprocessError):
        pass
    return here


def clip(value, n=MAX_TEXT):
    text = value if isinstance(value, str) else json.dumps(value, indent=1, ensure_ascii=False, default=str)
    return text if len(text) <= n else text[:n] + f"\n... ({len(text) - n} more characters)"


def one_line(text, n=60):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + "…"


def event(lane, kind, label, text="", dur=0.0, error=False, turn=None):
    return {"lane": lane, "kind": kind, "label": one_line(label), "text": clip(text), "dur": round(float(dur or 0), 3),
            "error": bool(error), "turn": turn}


# ---------------------------------------------------------------- normalizing both trace formats

def verdict_events(t):
    out = []
    verify = (t.get("final_state") or {}).get("verify")
    if isinstance(verify, dict):
        bad = verify.get("test_timed_out") or (verify.get("test_exit") not in (0, None))
        out.append(event(VERIFIER, "verify", f"tests: exit {verify.get('test_exit')}"
                         + (" (timed out)" if verify.get("test_timed_out") else ""), verify, error=bad))
    g = t.get("grader") or {}
    if g:
        rewards = g.get("rewards") or {}
        parts = ", ".join(f"{k} {v.get('score')}×{v.get('weight')}" for k, v in rewards.items() if isinstance(v, dict))
        out.append(event(VERIFIER, "grader", f"reward {g.get('reward')}" + ("" if g.get("ok", True) else " (grader failed)"),
                         {"reward": g.get("reward"), "ok": g.get("ok", True), "rewards": rewards or None,
                          "signals": g.get("signals"), "breakdown": parts or None}, error=not g.get("ok", True)))
    return out


def from_harbor(t):
    """Harbor run: tool calls with timings; the agent's thinking is the time between them."""
    calls, agent = t.get("calls") or [], t.get("agent") or {}
    cfg = t.get("config") or {}
    events = [event(TASK, "task", f"task {t.get('task_id')}", {"task_id": t.get("task_id"), "config": cfg})]
    tool_time = sum(float(c.get("seconds") or 0) for c in calls)
    think = max(0.0, float(agent.get("seconds") or 0) - tool_time) / (len(calls) + 1) if agent else 0.0
    who = agent.get("agent") or cfg.get("agent") or "agent"
    for i, c in enumerate(calls):
        events.append(event(MODEL, "decide", f"{who} decides step {i + 1}",
                            f"{who} ({agent.get('model') or cfg.get('model') or '?'}) picks its next action.\n"
                            f"Harbor does not record the model's text; about {think:.1f}s of the agent's time "
                            "is spread over each gap between tool calls.", think, turn=i + 1))
        args = c.get("args") or {}
        events.append(event(TOOLS, "call", f"{c.get('tool')}: {args.get('command') or args.get('path') or args}",
                            args.get("command") if isinstance(args.get("command"), str) else args, turn=i + 1))
        events.append(event(ENV, "result", ("error: " if c.get("is_error") else "") + one_line(c.get("result") or "(empty)"),
                            c.get("result") or "(empty)", c.get("seconds"), c.get("is_error"), turn=i + 1))
    if agent:
        events.append(event(MODEL, "final", f"{who} finishes ({agent.get('subtype') or 'done'})",
                            {"final_text": agent.get("final_text"), "turns": agent.get("num_turns"),
                             "cost_usd": agent.get("cost_usd"), "usage": agent.get("usage"),
                             "exit_code": agent.get("exit_code"), "timed_out": agent.get("timed_out"),
                             "stderr_tail": agent.get("stderr_tail")}, think,
                            agent.get("is_error") or agent.get("timed_out")))
    return events + verdict_events(t)


def text_of(content):
    if isinstance(content, list):                         # content blocks
        return "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return content if isinstance(content, str) else json.dumps(content, default=str)


def from_harness(t):
    """Harness trajectory: the Event pool in messages[], with per-turn model latency and tool time."""
    latency = {c.get("turn"): (c.get("latency_ms") or 0) / 1000 for c in t.get("calls") or [] if isinstance(c, dict)}
    tool_ms = {}
    for s in t.get("steps") or []:
        tool_ms.setdefault(s.get("turn"), []).append((s.get("tool_ms") or 0) / 1000)
    events = []
    for m in t.get("messages") or []:
        p = m.get("payload", m) if isinstance(m, dict) else {}
        kind = m.get("kind") or {"system": "system", "user": "task", "assistant": "assistant", "tool": "tool_result"}.get(p.get("role"), "?")
        turn = m.get("turn")
        if kind in ("system", "task", "nudge"):
            events.append(event(TASK, kind, f"{kind}: {text_of(p.get('content'))}", text_of(p.get("content")), turn=turn))
        elif kind == "assistant":
            calls = p.get("tool_calls") or []
            events.append(event(MODEL, "assistant", f"turn {turn}: " + (text_of(p.get("content")) or f"{len(calls)} tool call(s)"),
                                text_of(p.get("content")) or "(no text; tool calls only)", latency.get(turn, 0), turn=turn))
            for c in calls:
                fn = c.get("function") or c
                events.append(event(TOOLS, "call", f"{fn.get('name')}: {fn.get('arguments') or fn.get('args')}",
                                    fn.get("arguments") or fn.get("args"), turn=turn))
        elif kind == "tool_result":
            raw = text_of(p.get("content"))
            try:
                out = json.loads(raw)
            except (TypeError, ValueError):
                out = raw
            err = isinstance(out, dict) and bool(out.get("error"))
            times = tool_ms.get(turn) or [0]
            events.append(event(ENV, "result", ("error: " if err else "") + one_line(out.get("output") if isinstance(out, dict) and "output" in out else out),
                                out, times.pop(0) if times else 0, err, turn=turn))
    if not events:                                        # older traces: steps only
        for s in t.get("steps") or []:
            events.append(event(MODEL, "assistant", f"turn {s.get('turn')}", "", (s.get("model_ms") or 0) / 1000, turn=s.get("turn")))
            if s.get("tool"):
                events.append(event(TOOLS, "call", f"{s.get('tool')}: {s.get('args')}", s.get("args"), turn=s.get("turn")))
                events.append(event(ENV, "result", one_line(s.get("observation")), s.get("observation"),
                                    (s.get("tool_ms") or 0) / 1000, turn=s.get("turn")))
    where = {"model": MODEL, "env": ENV, "scorer": VERIFIER, "harness": TASK}
    for e in t.get("errors") or []:
        events.append(event(where.get(e.get("where"), TASK), "error", f"{e.get('where')} error: {e.get('type')}", e, error=True))
    return events + verdict_events(t)


def normalize(t):
    harness = bool(t.get("messages") or t.get("steps"))
    events = from_harness(t) if harness else from_harbor(t)
    g, agent, cfg = t.get("grader") or {}, t.get("agent") or {}, t.get("config") or {}
    meta = {"format": "harness" if harness else "harbor", "task": t.get("task_id"), "model": t.get("model_id") or agent.get("model"),
            "agent": agent.get("agent") or cfg.get("agent"), "procedure": (g.get("signals") or {}).get("procedure") or cfg.get("procedure"),
            "reward": g.get("reward"), "ok": g.get("ok", True), "ended_by": t.get("ended_by"),
            "seconds": (t.get("totals") or {}).get("seconds") or agent.get("seconds"), "cost_usd": agent.get("cost_usd"),
            "turns": agent.get("num_turns") or len({e["turn"] for e in events if e["turn"] is not None}),
            "commit": ((t.get("tracking") or {}).get("code") or {}).get("commit")}
    for i, e in enumerate(events):
        e["i"] = i
    return {"lanes": LANES, "meta": meta, "events": events}


# ---------------------------------------------------------------- runs on disk

def safe_path(runs, rel):
    """The absolute path of rel if it is a .json file inside runs, else None (no escaping the folder)."""
    if not rel or not rel.endswith(".json"):
        return None
    base = os.path.realpath(runs)
    full = os.path.realpath(os.path.join(base, rel))
    try:
        inside = os.path.commonpath([base, full]) == base
    except ValueError:                                    # another drive on Windows
        return None
    return full if inside and os.path.isfile(full) else None


_list_cache = {}


def list_runs(runs):
    out = []
    for folder, _, files in os.walk(runs):
        for name in sorted(files):
            if not name.endswith(".json"):
                continue
            full = os.path.join(folder, name)
            key = (full, os.path.getmtime(full))
            if key not in _list_cache:
                try:
                    with open(full, encoding="utf-8") as f:
                        t = json.load(f)
                    g = t.get("grader") or {}
                    _list_cache[key] = {"agent": (t.get("config") or {}).get("agent") or (t.get("agent") or {}).get("agent"),
                                        "task": t.get("task_id"), "reward": g.get("reward"), "ok": g.get("ok", True),
                                        "events": len(t.get("calls") or []) + len(t.get("messages") or [])}
                except (OSError, ValueError, AttributeError):
                    _list_cache[key] = {"agent": None, "task": None, "reward": None, "ok": False, "events": 0, "unreadable": True}
            rel = os.path.relpath(full, runs).replace("\\", "/")
            out.append({"path": rel, "folder": os.path.dirname(rel), "name": name, **_list_cache[key]})
    return sorted(out, key=lambda r: r["path"])


# ---------------------------------------------------------------- the page

PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Brownout trace space</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{--bg:#0e1117;--panel:#161b24;--line:#263041;--ink:#e6e9ef;--mute:#8a94a6;--red:#e05252;--green:#3fb67a}
*{box-sizing:border-box}html,body{margin:0;height:100%;background:var(--bg);color:var(--ink);font:13px/1.45 system-ui,"Segoe UI",sans-serif}
#app{display:grid;grid-template-columns:1fr 380px;grid-template-rows:auto 1fr auto;height:100%}
header{grid-column:1/3;display:flex;gap:12px;align-items:center;padding:8px 14px;border-bottom:1px solid var(--line);background:var(--panel);flex-wrap:wrap}
h1{font-size:14px;margin:0;font-weight:600}select,button,input{background:#1f2633;color:var(--ink);border:1px solid var(--line);border-radius:6px;padding:4px 8px;font:inherit}
button{cursor:pointer}button:hover{border-color:#4a5a75}.meta{color:var(--mute);display:flex;gap:12px;flex-wrap:wrap}
.meta b{color:var(--ink);font-weight:600}.pass{color:var(--green)!important}.fail{color:var(--red)!important}
#stage{position:relative;min-height:0}canvas{display:block;width:100%;height:100%;cursor:grab}canvas:active{cursor:grabbing}
#hint{position:absolute;left:12px;bottom:10px;color:var(--mute);font-size:11px;pointer-events:none}
#legend{position:absolute;left:12px;top:10px;display:flex;gap:10px;font-size:11px;color:var(--mute)}
#legend span::before{content:"";display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px;background:var(--c);vertical-align:-1px}
aside{grid-row:2/4;grid-column:2;border-left:1px solid var(--line);background:var(--panel);display:flex;flex-direction:column;min-height:0}
aside .head{padding:12px 14px;border-bottom:1px solid var(--line)}aside .lane{font-size:11px;text-transform:uppercase;letter-spacing:.06em}
aside .label{font-size:14px;font-weight:600;margin:4px 0;word-break:break-word}aside .sub{color:var(--mute);font-size:12px}
pre{margin:0;padding:12px 14px;overflow:auto;flex:1;white-space:pre-wrap;word-break:break-word;font:12px/1.5 ui-monospace,Consolas,monospace;color:#cfd6e2}
footer{grid-column:1;display:flex;gap:10px;align-items:center;padding:8px 14px;border-top:1px solid var(--line);background:var(--panel)}
#scrub{flex:1}#step{color:var(--mute);min-width:110px;text-align:right}
</style></head><body><div id="app">
<header><h1>Trace space</h1><select id="pick" title="saved runs"><option>loading runs…</option></select>
<div class="meta" id="meta"></div></header>
<div id="stage"><canvas id="c"></canvas><div id="legend"></div>
<div id="hint">drag: orbit · shift+drag or right-drag: pan · wheel: zoom · click a block: read it · space: play/pause · ← →: step</div></div>
<aside><div class="head"><div class="lane" id="d-lane">—</div><div class="label" id="d-label">Pick a run, then press play.</div>
<div class="sub" id="d-sub"></div></div><pre id="d-text"></pre></aside>
<footer><button id="play">▶ Play</button><button id="back" title="previous event">◀</button><button id="fwd" title="next event">▶|</button>
<label class="sub">speed <select id="speed"><option value="0.25">¼×</option><option value="0.5" selected>½×</option><option value="1">1×</option><option value="2">2×</option><option value="4">4×</option></select></label>
<label><input type="checkbox" id="follow" checked> follow</label><button id="fit">whole run</button>
<input type="range" id="scrub" min="0" max="0" step="0.001" value="0"><span id="step">—</span></footer>
</div>
<script>
const COLORS=["#8b95a7","#d9774f","#4f86e8","#2fae9f","#9a7bd1"],RED="#e05252";
const $=id=>document.getElementById(id),cv=$("c"),ctx=cv.getContext("2d");
let ep=null,nodes=[],t=0,playing=false,speed=0.5,cam={yaw:-0.75,pitch:0.42,dist:16,tx:0,ty:0,tz:0},goal={x:0,y:0,z:0},shown=-1,typed=0;
const LANE_X=i=>(i-2)*3.2;
function hex(c,a){const n=parseInt(c.slice(1),16);return`rgba(${n>>16},${n>>8&255},${n&255},${a})`}
function shade(c,k){const n=parseInt(c.slice(1),16),f=v=>Math.max(0,Math.min(255,Math.round(v*k)));return`rgb(${f(n>>16)},${f(n>>8&255)},${f(n&255)})`}
function layout(){let z=0;nodes=ep.events.map((e,i)=>{if(i)z+=2.4+0.7*Math.log1p(ep.events[i-1].dur);
 const h=0.5+0.55*Math.log1p(e.dur);return{e,x:LANE_X(e.lane),z,h}});}
function view(){const cp=Math.cos(cam.pitch),eye={x:cam.tx+cam.dist*cp*Math.sin(cam.yaw),y:cam.ty+cam.dist*Math.sin(cam.pitch),z:cam.tz+cam.dist*cp*Math.cos(cam.yaw)};
 let f={x:cam.tx-eye.x,y:cam.ty-eye.y,z:cam.tz-eye.z};const fl=Math.hypot(f.x,f.y,f.z);f={x:f.x/fl,y:f.y/fl,z:f.z/fl};
 let r={x:f.z,y:0,z:-f.x};const rl=Math.hypot(r.x,r.z)||1;r={x:r.x/rl,y:0,z:r.z/rl};
 const u={x:r.y*f.z-r.z*f.y,y:r.z*f.x-r.x*f.z,z:r.x*f.y-r.y*f.x};return{eye,f,r,u}}
let V,W,H,F;
function P(x,y,z){const d={x:x-V.eye.x,y:y-V.eye.y,z:z-V.eye.z},dz=d.x*V.f.x+d.y*V.f.y+d.z*V.f.z;if(dz<0.2)return null;
 return{x:W/2+F*(d.x*V.r.x+d.y*V.r.y+d.z*V.r.z)/dz,y:H/2-F*(d.x*V.u.x+d.y*V.u.y+d.z*V.u.z)/dz,d:dz}}
function resize(){const r=cv.getBoundingClientRect(),s=devicePixelRatio||1;cv.width=r.width*s;cv.height=r.height*s;ctx.setTransform(s,0,0,s,0,0);W=r.width;H=r.height;F=H*0.95}
function line(a,b,col,w,dash){const p=P(...a),q=P(...b);if(!p||!q)return;ctx.strokeStyle=col;ctx.lineWidth=w;ctx.setLineDash(dash||[]);ctx.beginPath();ctx.moveTo(p.x,p.y);ctx.lineTo(q.x,q.y);ctx.stroke();ctx.setLineDash([])}
function arcPts(a,b){const pts=[],lift=1.2+Math.abs(a.x-b.x)*0.25;for(let k=0;k<=16;k++){const s=k/16,m=4*s*(1-s);
 pts.push([a.x+(b.x-a.x)*s,a.h+(b.h-a.h)*s+lift*m,a.z+(b.z-a.z)*s])}return pts}
function drawArc(a,b,col,w,dash){const pts=arcPts(a,b);ctx.strokeStyle=col;ctx.lineWidth=w;ctx.setLineDash(dash||[]);ctx.beginPath();let on=false;
 for(const q of pts){const p=P(...q);if(!p){on=false;continue}on?ctx.lineTo(p.x,p.y):ctx.moveTo(p.x,p.y);on=true}ctx.stroke();ctx.setLineDash([])}
function box(n,state){const w=0.55,{x,z,h}=n,c=n.e.error?RED:COLORS[n.e.lane];
 const v=[[x-w,0,z-w],[x+w,0,z-w],[x+w,0,z+w],[x-w,0,z+w],[x-w,h,z-w],[x+w,h,z-w],[x+w,h,z+w],[x-w,h,z+w]];
 const faces=[[4,5,6,7,1.0],[0,1,5,4,0.62],[1,2,6,5,0.78],[2,3,7,6,0.62],[3,0,4,7,0.78]];
 return faces.map(f=>{const ps=f.slice(0,4).map(i=>P(...v[i]));if(ps.some(p=>!p))return null;
  return{d:ps.reduce((s,p)=>s+p.d,0)/4,ps,fill:state==="future"?hex(c,0.10):shade(c,f[4]*(state==="now"?1.25:1)),
   stroke:state==="future"?hex(c,0.35):state==="now"?"#ffffff":shade(c,0.5)}}).filter(Boolean)}
function draw(){if(!W)resize();ctx.clearRect(0,0,W,H);
 if(!ep){ctx.fillStyle="#8a94a6";ctx.font="14px system-ui";ctx.fillText("Pick a run above.",W/2-60,H/2);return}
 const cur=Math.floor(t),frac=t-cur,end=nodes.length?nodes[nodes.length-1].z+3:10;
 cam.tx+=(goal.x-cam.tx)*0.08;cam.ty+=(goal.y-cam.ty)*0.08;cam.tz+=(goal.z-cam.tz)*0.08;V=view();
 for(let z=-4;z<=end+2;z+=2)line([LANE_X(0)-1.6,0,z],[LANE_X(4)+1.6,0,z],"#1a212d",1);
 for(let i=0;i<5;i++){line([LANE_X(i),0,-4],[LANE_X(i),0,end],hex(COLORS[i],0.35),1.5);
  const p=P(LANE_X(i),0.05,-3.2);if(p){ctx.fillStyle=COLORS[i];ctx.font="600 12px system-ui";ctx.textAlign="center";ctx.fillText(ep.lanes[i],p.x,p.y+16)}}
 for(let i=1;i<nodes.length;i++){const done=i<=cur;drawArc(nodes[i-1],nodes[i],done?"rgba(230,233,239,0.55)":"rgba(138,148,166,0.18)",done?1.6:1,done?null:[4,5])}
 const faces=[];nodes.forEach((n,i)=>{for(const f of box(n,i<cur?"past":i===cur?"now":"future"))faces.push(f)});faces.sort((a,b)=>b.d-a.d);
 for(const f of faces){ctx.beginPath();ctx.moveTo(f.ps[0].x,f.ps[0].y);for(const p of f.ps.slice(1))ctx.lineTo(p.x,p.y);ctx.closePath();ctx.fillStyle=f.fill;ctx.fill();ctx.strokeStyle=f.stroke;ctx.lineWidth=1;ctx.stroke()}
 ctx.textAlign="left";ctx.font="11px system-ui";
 nodes.forEach((n,i)=>{if(i>cur||Math.abs(i-cur)>6)return;const p=P(n.x+0.7,n.h+0.15,n.z);if(!p)return;ctx.fillStyle=i===cur?"#fff":"rgba(230,233,239,0.6)";ctx.fillText(n.e.label.slice(0,48),p.x,p.y)});
 if(cur+1<nodes.length&&frac>0){const pts=arcPts(nodes[cur],nodes[cur+1]),k=Math.min(16,Math.floor(frac*16)),q=P(...pts[k]);
  if(q){const g=ctx.createRadialGradient(q.x,q.y,0,q.x,q.y,14);g.addColorStop(0,"rgba(255,255,255,1)");g.addColorStop(1,"rgba(255,255,255,0)");ctx.fillStyle=g;ctx.beginPath();ctx.arc(q.x,q.y,14,0,7);ctx.fill()}}
 const last=nodes[nodes.length-1];if(last&&cur>=nodes.length-1){const p=P(last.x,last.h+1.4,last.z);if(p){const r=ep.meta.reward,pass=r>0&&ep.meta.ok;
  ctx.font="700 22px system-ui";ctx.textAlign="center";ctx.fillStyle=pass?"#3fb67a":RED;ctx.fillText(`reward ${r}`,p.x,p.y)}}}
function hop(i){const d=nodes[i]?nodes[i].e.dur:0;return(1300+700*Math.log1p(d))/speed}
function setT(v,fromUser){t=Math.max(0,Math.min(nodes.length-1,v));$("scrub").value=t;const i=Math.floor(t);
 if($("follow").checked||fromUser){const n=nodes[i],m=nodes[Math.min(i+1,nodes.length-1)],f=t-i;goal={x:n.x+(m.x-n.x)*f,y:1,z:n.z+(m.z-n.z)*f}}
 if(i!==shown)detail(i);$("step").textContent=`event ${i+1} / ${nodes.length}`}
function detail(i){shown=i;typed=0;const e=nodes[i].e;$("d-lane").textContent=ep.lanes[e.lane]+" · "+e.kind+(e.turn!=null?" · step "+e.turn:"");
 $("d-lane").style.color=e.error?RED:COLORS[e.lane];$("d-label").textContent=e.label;
 $("d-sub").textContent=(e.dur?`took ${e.dur.toFixed(2)} s`:"")+(e.error?"  ·  error":"");$("d-text").textContent=""}
function typeOn(){if(shown<0)return;const full=nodes[shown].e.text;if(typed<full.length){typed=playing?Math.min(full.length,typed+Math.ceil(full.length/40)+8):full.length;$("d-text").textContent=full.slice(0,typed)}}
let lastTs=0;function frame(ts){const dt=lastTs?ts-lastTs:0;lastTs=ts;
 if(playing&&ep){const i=Math.floor(t);if(i>=nodes.length-1){playing=false;$("play").textContent="▶ Play"}else setT(t+dt/hop(i))}
 typeOn();draw();requestAnimationFrame(frame)}
function meta(m){const box=$("meta");box.replaceChildren();const add=(k,v,cls)=>{if(v==null||v==="")return;const s=document.createElement("span");s.append(k+" ");const b=document.createElement("b");b.textContent=v;if(cls)b.className=cls;s.append(b);box.append(s)};
 add("task",m.task);add("agent",m.agent);add("model",m.model);add("procedure",m.procedure);add("reward",m.reward,m.reward>0&&m.ok?"pass":"fail");
 if(!m.ok)add("grader","failed","fail");add("turns",m.turns);add("time",m.seconds!=null?Math.round(m.seconds)+" s":null);add("cost",m.cost_usd!=null?"$"+m.cost_usd.toFixed(2):null);add("ended by",m.ended_by)}
async function load(path){const r=await fetch("/episode?path="+encodeURIComponent(path));if(!r.ok){$("d-label").textContent="Could not read "+path;return}
 ep=await r.json();layout();meta(ep.meta);$("scrub").max=Math.max(0,nodes.length-1);shown=-1;playing=false;$("play").textContent="▶ Play";
 setT(0,true);cam.tx=goal.x;cam.tz=goal.z;history.replaceState(null,"","?run="+encodeURIComponent(path))}
async function init(){resize();const legend=$("legend");["Task","Model","Tools","Environment","Verifier","error"].forEach((n,i)=>{const s=document.createElement("span");s.textContent=n;s.style.setProperty("--c",i<5?COLORS[i]:RED);legend.append(s)});
 const runs=await(await fetch("/runs")).json(),pick=$("pick");pick.replaceChildren();let group=null,og;
 for(const r of runs){if(r.folder!==group){group=r.folder;og=document.createElement("optgroup");og.label=group||"runs";pick.append(og)}
  const o=document.createElement("option");o.value=r.path;o.textContent=`${r.task||r.name} · ${r.agent||"?"} · reward ${r.reward}`;og.append(o)}
 if(!runs.length){pick.replaceChildren(new Option("no runs found under runs/",""));return}
 const want=new URLSearchParams(location.search).get("run")||document.body.dataset.start||runs[0].path;pick.value=want;load(pick.value||runs[0].path)}
$("pick").onchange=e=>load(e.target.value);
$("play").onclick=()=>{if(!ep)return;if(t>=nodes.length-1)setT(0,true);playing=!playing;$("play").textContent=playing?"❚❚ Pause":"▶ Play"};
$("back").onclick=()=>{playing=false;$("play").textContent="▶ Play";setT(Math.ceil(t)-1,true)};
$("fwd").onclick=()=>{playing=false;$("play").textContent="▶ Play";setT(Math.floor(t)+1,true)};
$("speed").onchange=e=>speed=+e.target.value;$("scrub").oninput=e=>{playing=false;$("play").textContent="▶ Play";setT(+e.target.value,true)};
$("fit").onclick=()=>{if(!nodes.length)return;$("follow").checked=false;const z=nodes[nodes.length-1].z;goal={x:0,y:0,z:z/2};cam.dist=Math.max(16,z*0.9);cam.pitch=0.55};
let drag=null;cv.oncontextmenu=e=>e.preventDefault();
cv.onmousedown=e=>{drag={x:e.clientX,y:e.clientY,pan:e.shiftKey||e.button===2,moved:false}};
addEventListener("mouseup",e=>{if(drag&&!drag.moved)pickAt(e);drag=null});
addEventListener("mousemove",e=>{if(!drag)return;const dx=e.clientX-drag.x,dy=e.clientY-drag.y;if(Math.abs(dx)+Math.abs(dy)>3)drag.moved=true;drag.x=e.clientX;drag.y=e.clientY;
 if(drag.pan){$("follow").checked=false;const s=cam.dist/600;goal.x-=(dx*Math.cos(cam.yaw))*s;goal.z+=(dx*Math.sin(cam.yaw))*s;goal.y+=dy*s}
 else{cam.yaw-=dx*0.006;cam.pitch=Math.max(0.05,Math.min(1.45,cam.pitch+dy*0.005))}});
cv.onwheel=e=>{e.preventDefault();cam.dist=Math.max(4,Math.min(400,cam.dist*Math.exp(e.deltaY*0.001)))};
function pickAt(e){if(!ep)return;const r=cv.getBoundingClientRect(),mx=e.clientX-r.left,my=e.clientY-r.top;let best=null,bd=28;
 nodes.forEach((n,i)=>{const p=P(n.x,n.h/2,n.z);if(!p)return;const d=Math.hypot(p.x-mx,p.y-my);if(d<bd){bd=d;best=i}});
 if(best!=null){playing=false;$("play").textContent="▶ Play";setT(best,true);typed=1e9}}
addEventListener("keydown",e=>{if(e.target.tagName==="SELECT")return;if(e.code==="Space"){e.preventDefault();$("play").click()}else if(e.key==="ArrowRight")$("fwd").click();else if(e.key==="ArrowLeft")$("back").click()});
addEventListener("resize",resize);init();requestAnimationFrame(frame);
</script></body></html>
"""


def make_handler(runs, start=""):
    page = PAGE.replace('<body>', f'<body data-start="{start}">' if start and all(c not in start for c in '"<>&') else '<body>', 1)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
            if host not in LOCAL_HOSTS:
                return self.reply(403, "text/plain", b"local only")
            url = urlparse(self.path)
            if url.path == "/":
                return self.reply(200, "text/html; charset=utf-8", page.encode())
            if url.path == "/runs":
                return self.reply(200, "application/json", json.dumps(list_runs(runs)).encode())
            if url.path == "/episode":
                full = safe_path(runs, (parse_qs(url.query).get("path") or [""])[0])
                if not full:
                    return self.reply(404, "text/plain", b"no such run")
                try:
                    with open(full, encoding="utf-8") as f:
                        body = json.dumps(normalize(json.load(f)), default=str)
                except (OSError, ValueError) as e:
                    return self.reply(422, "text/plain", f"cannot read this run: {e}".encode())
                return self.reply(200, "application/json", body.encode())
            return self.reply(404, "text/plain", b"not found")

        def reply(self, code, ctype, body):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; connect-src 'self'")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    return Handler


def main(argv=None):
    p = argparse.ArgumentParser(prog="trace_space", description=__doc__.split("\n\n")[0])
    p.add_argument("run", nargs="?", help="a run file to open first (under the runs folder)")
    p.add_argument("--runs", help="the runs folder (default: runs/ of this checkout or of the main worktree)")
    p.add_argument("--port", type=int, default=PORT)
    p.add_argument("--no-open", action="store_true")
    a = p.parse_args(argv)
    runs = os.path.abspath(a.runs) if a.runs else runs_root()
    start = ""
    if a.run:
        full = os.path.abspath(a.run)
        start = os.path.relpath(full, runs).replace("\\", "/") if safe_path(runs, os.path.relpath(full, runs)) else ""
        if not start:
            print(f"  {a.run} is not a .json file under {runs}; opening the run list instead")
    url = f"http://127.0.0.1:{a.port}/" + (f"?run={start}" if start else "")
    try:
        server = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(runs, start))
    except OSError:
        print(f"  port {a.port} is taken: trace space is probably already running at {url}")
        if not a.no_open:
            webbrowser.open(url)
        return 1
    print(f"  trace space: {url}  (runs: {runs}; Ctrl+C to stop)")
    if not a.no_open:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
