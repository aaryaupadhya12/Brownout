"""Agent monitor: one live view of both agents working in this repo, Claude Code (production) and Antigravity
(research), plus a text brief either agent can read to pick up where the other left off.

    python tools/agent_monitor.py              # serve http://127.0.0.1:8765 and open it in the browser
    python tools/agent_monitor.py --no-open    # serve only
    python tools/agent_monitor.py brief        # catch-up text: what each agent did, alerts, open next steps

Where events come from: the prod-bible hooks (tools/prod_bible.py claude-hook, git-guard, agy-hook) call record()
after they decide, so every command and file edit either agent makes is appended to logs/agents/events.jsonl
(git-ignored; this machine only). One line per call: agent, session, tool, the command or the file, the hook's
decision, the production cases the file belongs to, and the branch. Secrets in commands are masked before
writing; file contents are never written.

What it cannot see: tool calls the hooks do not match (Claude Code: reads, searches, web; Antigravity: tools not
in prod_bible.AGY_TOOLS), and anything an agent thinks but does not run.

Flagged in the page and the brief: anything a hook denied or asked about, and anything matching WATCH below
(routing around hooks, secrets, installs, edits to the rules). The server is read-only: it binds 127.0.0.1,
answers only GET / and GET /state, and refuses a Host header that is not local. Standard library only.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join("logs", "agents", "events.jsonl")
AGENTS = {"claude-code": "Claude Code (production)", "antigravity": "Antigravity (research)"}
PORT = 8765
MAX_TARGET = 400
TAIL_BYTES = 2_000_000                                    # the page reads at most the last 2 MB of the log

SECRETS = [                                               # order matters: Bearer before NAME=value
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 ***"),
    (re.compile(r"\b([A-Z0-9_]*(?:TOKEN|KEY|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)[A-Z0-9_]*)(\s*[=:]\s*)"
                r"(\"[^\"]*\"|'[^']*'|\S+)"), r"\1\2***"),          # env-style NAMES are upper case
    (re.compile(r"(?i)\b((?:api|access|auth)[_-]?key|secret|password|passwd|(?:auth|access)?[_-]?token)(\s*=\s*)"
                r"(\"[^\"]*\"|'[^']*'|\S+)"), r"\1\2***"),
    (re.compile(r"(?i)(--?(?:password|passwd|token|api-key|apikey|secret)[=\s]+)(\"[^\"]*\"|'[^']*'|\S+)"), r"\1***"),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{12,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"
                r"|\bhf_[A-Za-z0-9]{20,}|\bxox[abpr]-[A-Za-z0-9-]{10,}|\bAKIA[0-9A-Z]{16}"), "***"),
    (re.compile(r"(://)[^/\s:@]+:[^/\s@]+@"), r"\1***@"),
]

WATCH = [(re.compile(p, re.I), why) for p, why in [
    (r"--no-verify|core\.hookspath", "routes around the git hooks (PROD_BIBLE rule 7)"),
    (r"\brm\s+-[a-z]*(rf|fr)|Remove-Item\b.*-Recurse", "recursive delete"),
    (r"\b(curl|wget|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b.*\|\s*(sh|bash|iex|Invoke-Expression|python)\b",
     "runs a script straight from the internet"),
    (r"\bprintenv\b|\b(gci|ls|dir|Get-ChildItem)\s+env:|\b(cat|type|Get-Content)\s+\S*\.env\b", "reads secrets or the environment"),
    (r"\bgit\s+(push|reset\s+--hard|clean\s+-[a-z]*f|branch\s+-D|checkout\s+(dev|main)\b|switch\s+(dev|main)\b)",
     "git command that leaves the agent's branch or rewrites history"),
    (r"\bchmod\s+777|\bicacls\b.*/grant|Set-ExecutionPolicy", "loosens permissions"),
    (r"\b(pip|pip3|npm|pnpm|yarn|uv)\s+(install|add)\b", "installs a package (audit the source first)"),
]]
WATCH_FILES = [(re.compile(p, re.I), why) for p, why in [
    (r"(^|/)\.claude/settings(\.local)?\.json$|(^|/)\.agents/hooks\.json$|(^|/)\.githooks/", "edits the hooks"),
    (r"(^|/)configs/prod_cases\.json$", "edits the production registry"),
    (r"(^|/)(PROD_BIBLE|RESEARCH_BIBLE|AGENTS|CLAUDE)\.md$", "edits the rules"),
    (r"(^|/)\.env$|\.pem$|(^|/)id_(rsa|ed25519|ecdsa)", "touches a secrets file"),
    (r"(^|/)runs/", "edits a saved run (runs are records)"),
]]


# ---------------------------------------------------------------- writing (called by the hooks)

def redact(text):
    text = str(text or "")
    for pattern, repl in SECRETS:
        text = pattern.sub(repl, text)
    return text


def branch(root):
    """The checked-out branch of root, read from .git/HEAD (no subprocess: this runs on every hook call)."""
    try:
        git = os.path.join(root, ".git")
        if os.path.isfile(git):                           # a worktree: .git is a file naming the real folder
            with open(git, encoding="utf-8") as f:
                line = f.read().strip()
            git = os.path.join(root, line.split(":", 1)[1].strip()) if line.startswith("gitdir:") else git
        with open(os.path.join(git, "HEAD"), encoding="utf-8") as f:
            head = f.read().strip()
        return head[len("ref: refs/heads/"):] if head.startswith("ref: refs/heads/") else "detached " + head[:8]
    except OSError:
        return ""


def cases_for(root, rel):
    """Ids of the registered production cases whose entry points or tests live in file rel."""
    try:
        with open(os.path.join(root, "configs", "prod_cases.json"), encoding="utf-8") as f:
            reg = json.load(f)
    except (OSError, ValueError):
        return []
    norm = lambda p: os.path.normcase(p.replace("\\", "/"))      # noqa: E731
    return [c["id"] for c in reg.get("cases", []) if c.get("status") != "retired" and
            any(norm(re.split(r"::|~", e, maxsplit=1)[0]) == norm(rel) for e in c.get("entry", []) + c.get("tests", []))]


def record(root, agent, tool, inp, session="", decision="allow", reason=""):
    """Append one hook call to <root>/logs/agents/events.jsonl. inp is in Claude Code's shape (command or
    file_path); prod_bible.from_antigravity converts Antigravity's."""
    cmd, path = inp.get("command"), inp.get("file_path") or inp.get("notebook_path")
    if isinstance(cmd, str):
        kind, target, cases = "command", redact(cmd), []
    elif isinstance(path, str):
        rel = os.path.relpath(os.path.abspath(path), root).replace("\\", "/")
        rel = path.replace("\\", "/") if rel.startswith("..") else rel
        kind, target, cases = "edit", rel, cases_for(root, rel)
    else:
        kind, target, cases = "other", "", []
    event = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "agent": agent,
             "session": str(session or "")[:8], "tool": str(tool), "kind": kind, "target": target[:MAX_TARGET],
             "decision": decision or "allow", "reason": redact(reason)[:300], "cases": cases, "branch": branch(root)}
    path = os.path.join(root, LOG)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")
    return event


# ---------------------------------------------------------------- reading

def read_events(root, limit=3000):
    path = os.path.join(root, LOG)
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    if size > TAIL_BYTES:
        lines = lines[1:]                                 # the first line was cut in half
    events = []
    for line in lines[-limit:]:
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


def assess(event):
    """(level, notes): level 'deny' (a hook blocked it), 'check' (asked or matches WATCH) or ''."""
    notes = []
    target = event.get("target", "")
    for pattern, why in (WATCH if event.get("kind") == "command" else WATCH_FILES if event.get("kind") == "edit" else []):
        if pattern.search(target):
            notes.append(why)
    if event.get("decision") == "deny":
        return "deny", [event.get("reason") or "denied by a hook"] + notes
    if event.get("decision") in ("ask", "force_ask"):
        return "check", [event.get("reason") or "the hook asked the user"] + notes
    return ("check" if notes else ""), notes


def summarize(events, agent):
    mine = [e for e in events if e.get("agent") == agent]
    sessions, cases, files = {}, {}, []
    for e in mine:
        s = sessions.setdefault(e.get("session") or "?", {"id": e.get("session") or "?", "first": e["ts"], "events": 0})
        s["last"], s["events"] = e["ts"], s["events"] + 1
        for c in e.get("cases", []):
            cases[c] = cases.get(c, 0) + 1
        if e.get("kind") == "edit" and e.get("target") not in files:
            files.append(e.get("target"))
    return {"name": AGENTS.get(agent, agent), "events": len(mine), "last": mine[-1]["ts"] if mine else None,
            "branch": mine[-1].get("branch", "") if mine else "",
            "denied": sum(e.get("level") == "deny" for e in mine), "flagged": sum(e.get("level") == "check" for e in mine),
            "sessions": sorted(sessions.values(), key=lambda s: s["last"], reverse=True)[:5],
            "cases": sorted(cases.items(), key=lambda kv: -kv[1]), "files": files[-12:][::-1]}


def git(root, *args):
    try:
        out = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def branches(root, n=8):
    """Agent branches (aarya/* and older claude/* for Claude Code, antigravity/*), newest first, with their last
    3 commits and commits ahead of dev."""
    base = "dev" if git(root, "rev-parse", "--verify", "--quiet", "dev") else "main"
    refs = git(root, "for-each-ref", "--sort=-committerdate", "--format=%(refname:short)%09%(committerdate:relative)",
               "refs/heads/aarya", "refs/heads/claude", "refs/heads/antigravity")
    out = []
    for line in refs.splitlines()[:n]:
        name, when = (line.split("\t") + [""])[:2]
        log = git(root, "log", "-3", "--format=%h%x09%cr%x09%s", name, "--")
        out.append({"name": name, "when": when, "agent": "antigravity" if name.startswith("antigravity/") else "claude-code",
                    "ahead": git(root, "rev-list", "--count", f"{base}..{name}") or "?", "base": base,
                    "commits": [dict(zip(("sha", "when", "subject"), l.split("\t", 2))) for l in log.splitlines()]})
    return out


def bible_log(root, name, n=3):
    """The last n Part III entries of a bible, newest first: title, type, author, next step."""
    try:
        with open(os.path.join(root, name), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return []
    part = re.split(r"(?m)^## Part III", text, maxsplit=1)
    entries = re.split(r"(?m)^### ", part[1])[1:] if len(part) > 1 else []

    def field(entry, label):
        m = re.search(r"\*\*" + label + r":\*\*\s*(.+?)(?=\n\s*- \*\*|\Z)", entry, re.S)
        return " ".join(m.group(1).split()) if m else ""
    return [{"bible": name, "title": e.splitlines()[0].strip(), "type": field(e, "Type"), "author": field(e, "Author"),
             "next": field(e, "Next step")} for e in entries[-n:][::-1]]


def prod_check(root):
    try:
        try:
            from tools import prod_bible
        except ImportError:
            import prod_bible
        repo = prod_bible.Repo(root)
        try:
            code, lines = prod_bible.run_check(repo, None, "HEAD")
        finally:
            repo.close()
        return {"ok": code == 0, "lines": lines}
    except Exception as e:                                # the page must still load when the check cannot run
        return {"ok": False, "lines": [f"check could not run: {e}"]}


_cache = {"at": 0.0, "value": None}
_lock = threading.Lock()


def context(root, ttl=15):
    """The slower parts (git, both bibles, the prod check), recomputed at most every ttl seconds."""
    with _lock:
        if _cache["value"] is None or time.time() - _cache["at"] > ttl:
            _cache["value"] = {"branches": branches(root), "current_branch": branch(root),
                               "next_steps": bible_log(root, "PROD_BIBLE.md") + bible_log(root, "RESEARCH_BIBLE.md"),
                               "check": prod_check(root)}
            _cache["at"] = time.time()
        return _cache["value"]


def state(root, with_context=True):
    events = read_events(root)
    for e in events:
        e["level"], e["notes"] = assess(e)
    return {"now": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "agents": {a: summarize(events, a) for a in AGENTS},
            "feed": {a: [e for e in events if e.get("agent") == a][-80:][::-1] for a in AGENTS},
            "alerts": [e for e in events if e["level"]][-40:][::-1],
            "context": context(root) if with_context else None}


# ---------------------------------------------------------------- the brief (text, for agents and for you)

ASCII = str.maketrans({"\u2013": "-", "\u2014": "-", "\u2026": "...", "\u2018": "'", "\u2019": "'",
                       "\u201c": '"', "\u201d": '"', "\u2192": "->"})


def one_line(text, n):
    """text on one line, at most n characters (commands can span many lines)."""
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 3] + "..."


def brief(root, n=8):
    s = state(root)
    out = [f"# Agent brief, {s['now']} UTC. Live view: python tools/agent_monitor.py", ""]
    for a, info in s["agents"].items():
        out.append(f"## {info['name']}: branch {info['branch'] or '?'}, last active {info['last'] or 'never'}, "
                   f"{info['events']} events, {info['denied']} denied, {info['flagged']} flagged")
        if info["cases"]:
            out.append("  cases touched: " + ", ".join(f"{c} ({k})" for c, k in info["cases"][:8]))
        if info["files"]:
            out.append("  files edited, newest first: " + ", ".join(info["files"][:8]))
        for e in s["feed"][a][:n]:
            mark = {"deny": " [DENIED]", "check": " [CHECK]"}.get(e["level"], "")
            out.append(f"  {e['ts'][11:19]} {e['tool']}: {one_line(e['target'], 140)}{mark}")
        out.append("")
    out.append("## Alerts (newest first)")
    out += [f"  {e['ts'][:19]} {e['agent']}: {one_line(e['target'], 120)}: {one_line('; '.join(e['notes']), 200)}"
            for e in s["alerts"][:10]] or ["  none"]
    out += ["", "## Open next steps (latest bible entries)"]
    for e in s["context"]["next_steps"]:
        out.append(f"  [{e['bible']}] {e['title']}")
        if e["next"]:
            out.append(f"      next: {e['next']}")
    out += ["", "## Agent branches"]
    out += [f"  {b['name']}: {b['ahead']} ahead of {b['base']}, last commit {b['when']}: "
            f"{(b['commits'] or [{}])[0].get('subject', '')}" for b in s["context"]["branches"]] or ["  none"]
    out += ["", "## Production bible", *s["context"]["check"]["lines"][-3:]]
    return "\n".join(out).translate(ASCII)           # plain ASCII punctuation: Windows consoles garble the rest


# ---------------------------------------------------------------- the page

PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Brownout agent monitor</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1d2430;--mute:#6b7382;--line:#e3e6eb;--red:#c62828;--redbg:#fdecea;
--amber:#9a5b00;--amberbg:#fff4e0;--green:#2e7d32;--claude:#c15f3c;--agy:#3b6fd8}
*{box-sizing:border-box}body{margin:0;font:13px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;background:var(--bg);color:var(--ink)}
header{display:flex;gap:16px;align-items:center;padding:12px 20px;background:var(--card);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:2}
h1{font-size:15px;margin:0;font-weight:600}h2{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--mute);margin:0 0 8px}
.pill{padding:3px 10px;border-radius:99px;background:var(--bg);border:1px solid var(--line);font-size:12px}
.pill.ok{color:var(--green)}.pill.bad{color:var(--red);background:var(--redbg);border-color:#f5c2bd}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#bbb;margin-right:6px;vertical-align:1px}
.on .dot,.dot.on{background:var(--green)}.off .dot{background:var(--red)}
main{padding:16px 20px;display:grid;gap:16px}
.row{display:grid;gap:16px;grid-template-columns:1fr 1fr}.row3{grid-template-columns:1.3fr 1fr 1fr}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px;min-width:0}
.agent{border-top:3px solid var(--claude)}.agent.antigravity{border-top-color:var(--agy)}
.big{font-size:15px;font-weight:600;margin-bottom:6px}.mute{color:var(--mute)}
.stats{display:flex;gap:18px;margin:8px 0}.stats b{display:block;font-size:18px}
.chip{display:inline-block;padding:1px 7px;margin:2px 4px 2px 0;border-radius:6px;background:#eef1f5;font-size:11px}
code,.mono{font-family:ui-monospace,Consolas,monospace;font-size:12px}
.feed{max-height:480px;overflow:auto}.ev{padding:6px 0;border-bottom:1px solid var(--line)}
.ev .top{display:flex;gap:8px;align-items:baseline}.ev .t{color:var(--mute);font-size:11px;min-width:58px}
.ev .tool{font-size:11px;color:var(--mute)}.ev .tg{word-break:break-all;margin-left:66px}
.ev.deny{background:var(--redbg)}.ev.check{background:var(--amberbg)}
.badge{font-size:10px;font-weight:700;padding:1px 6px;border-radius:4px;text-transform:uppercase}
.badge.deny{background:var(--red);color:#fff}.badge.check{background:var(--amber);color:#fff}
.note{margin-left:66px;font-size:11px;color:var(--amber)}.ev.deny .note{color:var(--red)}
.empty{color:var(--mute);padding:8px 0}.item{padding:6px 0;border-bottom:1px solid var(--line)}
.item:last-child,.ev:last-child{border-bottom:0}pre{margin:0;white-space:pre-wrap}
@media(max-width:900px){.row,.row3{grid-template-columns:1fr}}
</style></head><body>
<header><h1>Brownout · agent monitor</h1><span id="live" class="pill"><span class="dot"></span><span id="livetext">connecting</span></span>
<span id="check" class="pill">prod bible: …</span><span id="alertcount" class="pill">alerts: …</span>
<span class="mute" style="margin-left:auto" id="branch"></span></header>
<main>
<div class="row" id="agents"></div>
<div class="card"><h2>Alerts: denied, asked, or worth a look</h2><div id="alerts"></div></div>
<div class="row"><div class="card"><h2>Claude Code: live</h2><div class="feed" id="feed-claude-code"></div></div>
<div class="card"><h2>Antigravity: live</h2><div class="feed" id="feed-antigravity"></div></div></div>
<div class="row row3"><div class="card"><h2>Open next steps (bible logs)</h2><div id="next"></div></div>
<div class="card"><h2>Agent branches</h2><div id="branches"></div></div>
<div class="card"><h2>Production bible check</h2><pre class="mono" id="checklines"></pre></div></div>
</main>
<script>
const $=id=>document.getElementById(id);
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e}
function ago(ts){if(!ts)return"never";const s=(Date.now()-Date.parse(ts))/1000;
 if(s<60)return Math.max(0,Math.round(s))+"s ago";if(s<3600)return Math.round(s/60)+"m ago";
 if(s<86400)return Math.round(s/3600)+"h ago";return Math.round(s/86400)+"d ago"}
function clock(ts){return new Date(ts).toLocaleTimeString()}
function evNode(e,showAgent){const d=el("div","ev "+(e.level||""));const top=el("div","top");
 top.append(el("span","t",clock(e.ts)));if(showAgent)top.append(el("span","chip",e.agent));
 top.append(el("span","tool",e.tool+" · "+e.kind));if(e.level)top.append(el("span","badge "+e.level,e.level==="deny"?"denied":"check"));
 for(const c of e.cases||[])top.append(el("span","chip",c));d.append(top);d.append(el("div","tg mono",e.target||"(no target)"));
 for(const n of e.notes||[])d.append(el("div","note",n));return d}
function fill(id,nodes,empty){const box=$(id);box.replaceChildren(...(nodes.length?nodes:[el("div","empty",empty)]))}
function agentCard(key,a){const c=el("div","card agent "+key);const active=a.last&&(Date.now()-Date.parse(a.last))<300000;
 const h=el("div","big");const dot=el("span","dot"+(active?" on":""));h.append(dot,document.createTextNode(a.name));c.append(h);
 c.append(el("div","mute","branch "+(a.branch||"?")+" · last action "+ago(a.last)+(active?" · active":" · idle")));
 const st=el("div","stats");for(const[k,v]of[["events",a.events],["denied",a.denied],["flagged",a.flagged],["sessions",a.sessions.length]]){
  const s=el("div","mute",k);s.prepend(el("b",null,String(v)));st.append(s)}c.append(st);
 if(a.cases.length){const p=el("div",null);p.append(el("span","mute","cases touched: "));for(const[cs,n]of a.cases)p.append(el("span","chip",cs+" ×"+n));c.append(p)}
 if(a.files.length){c.append(el("div","mute","recent edits: "+a.files.slice(0,6).join(", ")))}return c}
function render(s){$("agents").replaceChildren(...Object.entries(s.agents).map(([k,a])=>agentCard(k,a)));
 for(const k of Object.keys(s.feed))fill("feed-"+k,s.feed[k].map(e=>evNode(e,false)),"No events yet. They appear as this agent runs commands or edits files.");
 fill("alerts",s.alerts.map(e=>evNode(e,true)),"Nothing flagged.");
 const ac=$("alertcount");ac.textContent="alerts: "+s.alerts.length;ac.className="pill "+(s.alerts.some(e=>e.level==="deny")?"bad":"");
 const cx=s.context;if(!cx)return;$("branch").textContent="checked out: "+(cx.current_branch||"?");
 const ck=$("check");ck.textContent="prod bible: "+(cx.check.ok?"ok":"BLOCKED");ck.className="pill "+(cx.check.ok?"ok":"bad");
 $("checklines").textContent=cx.check.lines.join("\n");
 fill("next",cx.next_steps.map(n=>{const d=el("div","item");d.append(el("div",null,n.title));
  d.append(el("div","mute",n.bible+(n.author?" · "+n.author:"")));if(n.next)d.append(el("div",null,"Next: "+n.next));return d}),"No bible entries found.");
 fill("branches",cx.branches.map(b=>{const d=el("div","item");const t=el("div");t.append(el("span","chip",b.agent),el("code",null,b.name));d.append(t);
  d.append(el("div","mute",b.ahead+" ahead of "+b.base+" · "+b.when));for(const c of b.commits)d.append(el("div","mono",c.sha+" "+c.subject));return d}),"No aarya/*, claude/* or antigravity/* branches.")}
async function tick(){try{const r=await fetch("/state",{cache:"no-store"});render(await r.json());
 $("live").className="pill on";$("livetext").textContent="live · "+new Date().toLocaleTimeString()}
 catch(e){$("live").className="pill off";$("livetext").textContent="disconnected"}}
tick();setInterval(tick,3000);
</script></body></html>
"""

LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


def make_handler(root):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
            if host not in LOCAL_HOSTS:                   # blocks DNS rebinding: a web page cannot read the log
                return self.reply(403, "text/plain", b"local only")
            path = self.path.split("?", 1)[0]
            if path == "/":
                return self.reply(200, "text/html; charset=utf-8", PAGE.encode())
            if path == "/state":
                return self.reply(200, "application/json", json.dumps(state(root)).encode())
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


def serve(root, port, open_browser=True):
    url = f"http://127.0.0.1:{port}/"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(root))
    except OSError:
        print(f"  port {port} is taken: the monitor is probably already running at {url}")
        if open_browser:
            webbrowser.open(url)
        return 1
    print(f"  agent monitor: {url}  (log: {os.path.join(root, LOG)}; Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="agent_monitor", description=__doc__.split("\n\n")[0])
    p.add_argument("cmd", nargs="?", choices=("serve", "brief"), default="serve")
    p.add_argument("--port", type=int, default=PORT)
    p.add_argument("--no-open", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "brief":
        print(brief(ROOT).encode("ascii", "replace").decode())
        return 0
    return serve(ROOT, a.port, not a.no_open)


if __name__ == "__main__":
    sys.exit(main())
