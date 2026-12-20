"""Two version tracks for Brownout, pinned by SHA: public releases and side research.

    python -m tools.versions track                       # both tracks in the terminal, plus drift
    python -m tools.versions release 0.2.0 -m "notes"    # public release (clean tree, preflight PASS)
    python -m tools.versions research <slug> -m "notes" [--status open|done|dropped|promoted] [--attach FILE ...]
    python -m tools.versions dashboard [--open]          # writes logs/dashboard.html
    python -m tools.versions verify                      # the ledger's hash chain is intact
    python -m tools.versions snap <env>                  # run the env's checks; record a snap only if they pass
    python -m tools.versions run <env> --provider P --model M ...   # src.run, then log the run (costs money)
    python -m tools.versions scan [runs]                 # log saved trajectories not logged yet (read-only)
    python -m tools.board                                # drag-and-drop board in the browser

Ledger: versions/ledger.jsonl, committed, append-only. Every entry pins the commit SHA, its tree SHA,
each env folder's tree SHA, every versioned component (class `version = "x"`, PROMPT_VERSION) with its
file's blob SHA, the dataset commits, sha256 of attached files, and `prev`: the sha256 of the line
before it. Editing or deleting an old line breaks the chain; `verify` and tests/versions_test.py catch it.

Public:   semver x.y.z, one git tag v<x.y.z>. Needs a clean tree, and preflight to pass on everything
          since the previous public tag (PREFLIGHT_ACK=1 accepts what it flags, as on push).
Research: any slug; each `research` call appends an update (status, notes, files), never rewrites.
          It records which public release it was built on, so the two sides never blur.
Offline. Writes only versions/ledger.jsonl, a local git tag and logs/dashboard.html.
"""

import argparse
import ast
import glob
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEDGER = os.environ.get("BROWNOUT_LEDGER") or os.path.join(ROOT, "versions", "ledger.jsonl")   # tests override it
DASHBOARD = os.path.join(ROOT, "logs", "dashboard.html")
GENESIS = "0" * 64
STATUSES = ["open", "done", "dropped", "promoted"]


def git(*args, cwd=ROOT):
    out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    return out.stdout.rstrip() if out.returncode == 0 else ""   # rstrip: keep porcelain's leading space


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def rel(path):
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


# ---------------------------------------------------------------- what the repo is right now

def components():
    """Every `version = "..."` class attribute and PROMPT_VERSION under src/ and train/, with its file's blob SHA."""
    found = {}
    for path in sorted(glob.glob(os.path.join(ROOT, "src", "**", "*.py"), recursive=True)
                       + glob.glob(os.path.join(ROOT, "train", "**", "*.py"), recursive=True)):
        if "vendor" in path.split(os.sep) or "_template" in path.split(os.sep):
            continue
        try:
            tree = ast.parse(open(path, encoding="utf-8").read())
        except (SyntaxError, UnicodeDecodeError):
            continue
        blob = git("hash-object", path)
        for node in ast.walk(tree):
            body, owner = (node.body, node.name) if isinstance(node, ast.ClassDef) else (None, None)
            for stmt in body or []:
                if (isinstance(stmt, ast.Assign) and any(getattr(t, "id", "") == "version" for t in stmt.targets)
                        and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)):
                    found[f"{rel(path)}:{owner}"] = {"version": stmt.value.value, "blob": blob}
        for stmt in tree.body:
            if (isinstance(stmt, ast.Assign) and any(getattr(t, "id", "") == "PROMPT_VERSION" for t in stmt.targets)
                    and isinstance(stmt.value, ast.Constant)):
                found[f"{rel(path)}:PROMPT_VERSION"] = {"version": str(stmt.value.value), "blob": blob}
    return found


def env_trees(commit):
    """Each env folder's git tree SHA at `commit` (a folder's content hash, clean and reproducible)."""
    trees = {}
    for family in sorted(glob.glob(os.path.join(ROOT, "src", "envs", "*", "*", ""))):
        folder = rel(family.rstrip("/\\"))
        if any(part.startswith(("_", ".")) for part in folder.split("/")):
            continue
        sha = git("rev-parse", f"{commit}:{folder}")
        if sha:
            trees[folder] = sha
    return trees


def read_dotenv():
    values = {}
    path = os.path.join(ROOT, ".env")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            key, eq, value = line.strip().partition("=")
            if eq and not key.startswith("#") and key.endswith("_ROOT"):     # paths only, never secrets
                values[key.strip()] = value.strip().strip('"')
    return values


def datasets():
    """Commit of every <NAME>_ROOT dataset checkout in .env, and every BUILD.json dataset pin."""
    pins = {}
    for key, path in read_dotenv().items():
        path = os.environ.get(key, path)
        if os.path.isdir(path):
            pins[key] = git("rev-parse", "HEAD", cwd=path) or "not a git checkout"
        else:
            pins[key] = "missing"
    for build in glob.glob(os.path.join(ROOT, "src", "envs", "**", "BUILD.json"), recursive=True):
        ds = json.load(open(build, encoding="utf-8")).get("dataset", {})
        pins[rel(os.path.dirname(build))] = ds.get("commit") or "unpinned"
    return pins


def snapshot(attach=()):
    head = git("rev-parse", "HEAD")
    dirty = [line[3:] for line in git("status", "--porcelain").splitlines()
             if not line[3:].startswith(("logs/", "versions/"))]
    return {
        "git": {"sha": head, "tree": git("rev-parse", "HEAD^{tree}"), "branch": git("branch", "--show-current"),
                "dirty": bool(dirty), "dirty_files": dirty[:30], "subject": git("log", "-1", "--format=%s")},
        "envs": env_trees(head),
        "components": components(),
        "datasets": datasets(),
        "requirements": git("hash-object", os.path.join(ROOT, "requirements.txt")),
        "attachments": {rel(os.path.abspath(p)) if os.path.abspath(p).startswith(ROOT) else p: sha256_file(p)
                        for p in attach},
    }


# ---------------------------------------------------------------- the ledger

def load():
    if not os.path.exists(LEDGER):
        return []
    with open(LEDGER, encoding="utf-8") as f:
        return [line.rstrip("\n") for line in f if line.strip()]


def entries():
    return [json.loads(line) for line in load()]


def verify():
    """Return a list of problems; empty means every line links to the one before it."""
    problems, prev = [], GENESIS
    for i, line in enumerate(load(), 1):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            problems.append(f"line {i}: not JSON")
            prev = hashlib.sha256(line.encode()).hexdigest()
            continue
        if entry.get("prev") != prev:
            problems.append(f"line {i} ({entry.get('kind')} {entry.get('id')}): prev does not match line {i - 1}; "
                            f"a line before it was edited, removed or reordered")
        if entry.get("seq") != i:
            problems.append(f"line {i}: seq {entry.get('seq')} should be {i}")
        prev = hashlib.sha256(line.encode()).hexdigest()
    return problems


def append(entry):
    lines = load()
    problems = verify()
    if problems:
        raise SystemExit("ledger chain is broken, nothing written:\n  " + "\n  ".join(problems))
    entry = {"seq": len(lines) + 1, "prev": hashlib.sha256(lines[-1].encode()).hexdigest() if lines else GENESIS,
             **entry}
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    with open(LEDGER, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n")
    return entry


def last(kind, items=None):
    found = [e for e in (items if items is not None else entries()) if e["kind"] == kind]
    return found[-1] if found else None


def research_threads(items):
    """slug -> list of its updates, oldest first."""
    threads = {}
    for e in items:
        if e["kind"] == "research":
            threads.setdefault(e["id"], []).append(e)
    return threads


def drift(base, now):
    """What changed between a recorded snapshot and now, and versions that did not move when code did."""
    if not base:
        return {"envs": [], "components": [], "unbumped": [], "datasets": []}
    envs = sorted(k for k in set(base["envs"]) | set(now["envs"]) if base["envs"].get(k) != now["envs"].get(k))
    comps, unbumped = [], []
    for k in sorted(set(base["components"]) | set(now["components"])):
        a, b = base["components"].get(k), now["components"].get(k)
        if a == b:
            continue
        comps.append({"name": k, "from": a and a["version"], "to": b and b["version"]})
        if a and b and a["version"] == b["version"] and a["blob"] != b["blob"]:
            unbumped.append(k)
    ds = sorted(k for k in set(base["datasets"]) | set(now["datasets"])
                if base["datasets"].get(k) != now["datasets"].get(k))
    return {"envs": envs, "components": comps, "unbumped": unbumped, "datasets": ds}


# ---------------------------------------------------------------- commands

def cmd_release(args):
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.version):
        raise SystemExit("public versions are x.y.z, e.g. 0.2.0")
    items = entries()
    prev = last("public", items)
    if prev and tuple(map(int, args.version.split("."))) <= tuple(map(int, prev["id"].split("."))):
        raise SystemExit(f"{args.version} is not after the last public release {prev['id']}")
    snap = snapshot(args.attach)
    if snap["git"]["dirty"]:
        raise SystemExit("public releases need a clean tree. Uncommitted: " + ", ".join(snap["git"]["dirty_files"][:8]))
    if not args.skip_preflight:
        since = ["--base", prev["tag"]] if prev and git("rev-parse", "-q", "--verify", prev["tag"]) else []
        print(f"  running preflight on everything since {prev['tag'] if since else 'origin'} ...")
        if subprocess.call([sys.executable, os.path.join(ROOT, "tools", "preflight.py"), *since], cwd=ROOT):
            raise SystemExit("preflight did not pass: no release recorded")
    tag = f"v{args.version}"
    if git("rev-parse", "-q", "--verify", f"refs/tags/{tag}"):
        raise SystemExit(f"tag {tag} already exists")
    if not args.skip_preflight:                 # what passes now becomes static: later pushes must keep it passing
        if subprocess.call([sys.executable, os.path.join(ROOT, "tools", "preflight.py"), "--freeze"], cwd=ROOT):
            raise SystemExit("freezing the passing tests failed: no release recorded")
    d = drift(prev and prev["snapshot"], snap)
    entry = append({"kind": "public", "id": args.version, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "notes": args.message or "", "tag": tag, "snapshot": snap,
                    "since_last": {k: d[k] for k in ("envs", "unbumped", "datasets")} | {
                        "components": [c["name"] for c in d["components"]]}})
    subprocess.check_call(["git", "tag", "-a", tag, snap["git"]["sha"], "-m",
                           f"Brownout {args.version}\n\n{args.message or ''}\nledger seq {entry['seq']}"], cwd=ROOT)
    print(f"  public {args.version} recorded (seq {entry['seq']}) at {snap['git']['sha'][:12]}, tag {tag} (local)")
    if d["unbumped"]:
        print("  ! changed without a version bump: " + ", ".join(d["unbumped"]))
    print("  commit versions/ledger.jsonl and tools/frozen_tests.json, then push the branch and the tag: "
          "git push origin " + tag)
    return 0


def cmd_research(args):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", args.slug):
        raise SystemExit("research slugs are lowercase words with hyphens, e.g. strict-verifier-ablation")
    items = entries()
    thread = research_threads(items).get(args.slug, [])
    status = args.status or (thread[-1]["status"] if thread else "open")
    if status == "promoted" and not args.into:
        raise SystemExit("--status promoted needs --into <public version> that it went into")
    snap = snapshot(args.attach)
    base = last("public", items)
    entry = append({"kind": "research", "id": args.slug, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "status": status, "notes": args.message or "", "into": args.into or "",
                    "based_on": base["id"] if base else "", "update": len(thread) + 1, "snapshot": snap})
    dirty = " (+uncommitted changes, listed in the entry)" if snap["git"]["dirty"] else ""
    print(f"  research {args.slug} #{entry['update']} [{status}] recorded (seq {entry['seq']}) at "
          f"{snap['git']['sha'][:12]}{dirty}, on public {entry['based_on'] or '(none yet)'}")
    return 0


def cmd_track(args):
    items = entries()
    problems = verify()
    now = snapshot()
    pub = [e for e in items if e["kind"] == "public"]
    threads = research_threads(items)
    head = now["git"]
    print(f"\n  Brownout  {head['branch'] or '(detached)'} @ {head['sha'][:12]}{' +dirty' if head['dirty'] else ''}"
          f"   ledger: {len(items)} entries, chain {'OK' if not problems else 'BROKEN'}")
    for p in problems:
        print(f"  x {p}")
    print(f"\n  PUBLIC ({len(pub)})")
    for e in pub[-8:]:
        print(f"    v{e['id']:<9} {e['snapshot']['git']['sha'][:10]}  {e['time'][:10]}  {e['notes'][:60]}")
    if not pub:
        print("    none yet: python -m tools.versions release 0.1.0 -m \"...\"")
    print(f"\n  RESEARCH ({len(threads)} threads)")
    for slug, ups in sorted(threads.items(), key=lambda kv: kv[1][-1]["seq"], reverse=True)[:12]:
        e = ups[-1]
        print(f"    {slug[:28]:<28} {e['status']:<8} #{e['update']:<2} {e['snapshot']['git']['sha'][:10]}  "
              f"on v{e['based_on'] or '-':<7} {e['notes'][:40]}")
    if not threads:
        print("    none yet: python -m tools.versions research <slug> -m \"hypothesis\"")
    d = drift(pub[-1]["snapshot"] if pub else None, now)
    print(f"\n  SINCE {'v' + pub[-1]['id'] if pub else 'the start (no public release yet)'}")
    if pub:
        print(f"    envs changed:       {', '.join(x.split('/')[-1] for x in d['envs']) or 'none'}")
        print(f"    components changed: {', '.join(c['name'].split(':')[-1] + ' ' + str(c['from']) + '->' + str(c['to']) for c in d['components']) or 'none'}")
        print(f"    datasets changed:   {', '.join(d['datasets']) or 'none'}")
        for k in d["unbumped"]:
            print(f"    ! {k}: code changed, version still {now['components'][k]['version']}")
    print(f"\n  dashboard: python -m tools.versions dashboard --open")
    return 1 if problems else 0


def cmd_verify(args):
    problems = verify()
    print("  ledger chain OK" if not problems else "  ledger chain BROKEN:\n  " + "\n  ".join(problems))
    return 1 if problems else 0


# ---------------------------------------------------------------- dashboard

CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1b;--mute:#6b6b66;--line:#e4e3de;--pub:#1f5fbf;--res:#8a4fb8;
--ok:#2e7d32;--bad:#c62828;--warn:#b26a00;font-family:ui-sans-serif,system-ui,Segoe UI,sans-serif}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#1f1f1d;--ink:#ecebe6;--mute:#9a9992;--line:#33322f;
--pub:#6fa3ff;--res:#c595ec;--ok:#73c178;--bad:#ef7a7a;--warn:#e0a84a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font-size:14px;line-height:1.45}
main{max-width:1200px;margin:0 auto;padding:28px 24px 60px}h1{font-size:22px;margin:0}h2{font-size:15px;margin:0 0 10px}
.sub{color:var(--mute)}code,.sha{font-family:ui-monospace,Consolas,monospace;font-size:12.5px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:20px 0}
.tile,.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.tile b{display:block;font-size:22px;margin-top:2px}.tile span{color:var(--mute);font-size:12px}
.lanes{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin:16px 0}@media(max-width:800px){.lanes{grid-template-columns:1fr}}
.lane h2{display:flex;gap:8px;align-items:center}.dot{width:10px;height:10px;border-radius:50%}
.entry{border-left:3px solid var(--c);padding:8px 10px;margin:8px 0;background:var(--card);border-radius:0 8px 8px 0;border-top:1px solid var(--line);border-right:1px solid var(--line);border-bottom:1px solid var(--line)}
.entry .t{display:flex;justify-content:space-between;gap:8px;font-weight:600}.entry .m{color:var(--mute);font-size:12px}
.pill{font-size:11px;padding:1px 7px;border-radius:9px;border:1px solid var(--line);font-weight:500}
table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:5px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mute);font-weight:500;font-size:12px}.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--warn)}
section{margin:22px 0}details summary{cursor:pointer;color:var(--mute)}
"""


def esc(x):
    return html.escape(str(x))


def entry_html(e, color):
    s = e["snapshot"]["git"]
    if e["kind"] == "public":
        title, pill = f"v{e['id']}", f"tag {e['tag']}"
        extra = ", ".join(x.split(":")[-1] for x in e.get("since_last", {}).get("components", [])) or ""
        extra = f"<div class=m>components changed: {esc(extra)}</div>" if extra else ""
    else:
        title, pill = f"{e['id']} #{e['update']}", e["status"] + (f" → v{e['into']}" if e.get("into") else "")
        extra = f"<div class=m>built on public v{esc(e['based_on'])}</div>" if e.get("based_on") else \
            "<div class=m>no public release yet</div>"
    att = "".join(f"<div class=m><code>{esc(p)}</code> sha256 <span class=sha>{h[:16]}</span></div>"
                  for p, h in e["snapshot"].get("attachments", {}).items())
    dirty = " <span class=warn>+dirty</span>" if s["dirty"] else ""
    return (f"<div class=entry style='--c:{color}'><div class=t><span>{esc(title)}</span>"
            f"<span class=pill>{esc(pill)}</span></div>"
            f"<div class=m><span class=sha>{s['sha'][:12]}</span>{dirty} · {esc(s['branch'])} · {esc(e['time'][:16])}"
            f" · seq {e['seq']}</div><div>{esc(e['notes'])}</div>{extra}{att}</div>")


def cmd_dashboard(args):
    items, problems, now = entries(), verify(), snapshot()
    pub = [e for e in items if e["kind"] == "public"]
    threads = research_threads(items)
    d = drift(pub[-1]["snapshot"] if pub else None, now)
    g = now["git"]
    open_n = sum(1 for ups in threads.values() if ups[-1]["status"] == "open")
    tiles = [("HEAD", f"<span class=sha>{g['sha'][:10]}</span>", g["branch"] + (" · dirty" if g["dirty"] else " · clean")),
             ("Latest public", f"v{pub[-1]['id']}" if pub else "none", pub[-1]["time"][:10] if pub else "run: release 0.1.0"),
             ("Research threads", str(len(threads)), f"{open_n} open"),
             ("Envs", str(len(now["envs"])), f"{len(now['components'])} versioned components"),
             ("Ledger", f"<span class={'ok' if not problems else 'bad'}>{'chain OK' if not problems else 'BROKEN'}</span>",
              f"{len(items)} entries")]
    tiles_html = "".join(f"<div class=tile><span>{a}</span><b>{b}</b><span>{esc(c)}</span></div>" for a, b, c in tiles)

    lane_pub = "".join(entry_html(e, "var(--pub)") for e in reversed(pub)) or "<p class=sub>No public release yet.</p>"
    res_rows = []
    for slug, ups in sorted(threads.items(), key=lambda kv: kv[1][-1]["seq"], reverse=True):
        hist = "".join(entry_html(e, "var(--res)") for e in reversed(ups[:-1]))
        res_rows.append(entry_html(ups[-1], "var(--res)") +
                        (f"<details><summary>{len(ups) - 1} earlier update(s)</summary>{hist}</details>" if hist else ""))
    lane_res = "".join(res_rows) or "<p class=sub>No research recorded yet.</p>"

    comp_rows = []
    for k, v in sorted(now["components"].items()):
        before = pub[-1]["snapshot"]["components"].get(k) if pub else None
        state = ("<span class=warn>code changed, version not bumped</span>" if k in d["unbumped"]
                 else "<span class=sub>new since last public</span>" if pub and not before
                 else f"<span class=ok>bumped from {esc(before['version'])}</span>" if before and before["version"] != v["version"]
                 else "")
        path, _, name = k.partition(":")
        comp_rows.append(f"<tr><td>{esc(name)}</td><td><code>{esc(path)}</code></td><td>{esc(v['version'])}</td>"
                         f"<td class=sha>{v['blob'][:10]}</td><td>{state}</td></tr>")
    env_rows = "".join(f"<tr><td><code>{esc(k)}</code></td><td class=sha>{v[:10]}</td><td>"
                       f"{'<span class=warn>changed since v' + esc(pub[-1]['id']) + '</span>' if k in d['envs'] else ''}</td></tr>"
                       for k, v in now["envs"].items())
    ds_rows = "".join(f"<tr><td><code>{esc(k)}</code></td><td class=sha>{esc(v[:12])}</td><td>"
                      f"{'<span class=warn>changed since v' + esc(pub[-1]['id']) + '</span>' if k in d['datasets'] else ''}</td></tr>"
                      for k, v in now["datasets"].items())
    pf = os.path.join(ROOT, "logs", "preflight", "history.log")
    pf_rows = ""
    if os.path.exists(pf):
        for line in open(pf, encoding="utf-8").read().splitlines()[-8:][::-1]:
            cls = "ok" if " PASS " in f" {line} " else "bad" if "BLOCK" in line else "warn"
            pf_rows += f"<tr><td class='sha {cls}'>{esc(line[:160])}</td></tr>"
    chain = ("<p class=ok>Every entry links to the one before it (sha256). No old entry was edited or removed.</p>"
             if not problems else "".join(f"<p class=bad>{esc(p)}</p>" for p in problems))

    page = f"""<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Brownout versions</title><style>{CSS}</style></head><body><main>
<h1>Brownout: releases and research</h1>
<div class=sub>Generated {esc(time.strftime('%Y-%m-%d %H:%M'))} from <code>versions/ledger.jsonl</code> and the working tree at
<span class=sha>{g['sha'][:12]}</span>. Regenerate: <code>brownout dashboard</code></div>
<div class=tiles>{tiles_html}</div>
<div class=lanes>
<div class=lane><h2><span class=dot style="background:var(--pub)"></span>Public releases</h2>{lane_pub}</div>
<div class=lane><h2><span class=dot style="background:var(--res)"></span>Research (side track)</h2>{lane_res}</div>
</div>
<section class=card><h2>Versioned components now</h2><table><tr><th>component</th><th>file</th><th>version</th><th>blob SHA</th><th>since v{esc(pub[-1]['id']) if pub else '-'}</th></tr>{''.join(comp_rows)}</table></section>
<section class=card><h2>Environments (git tree SHA at HEAD)</h2><table><tr><th>folder</th><th>tree SHA</th><th></th></tr>{env_rows}</table></section>
<section class=card><h2>Datasets</h2><table><tr><th>source</th><th>commit</th><th></th></tr>{ds_rows or '<tr><td class=sub>none found</td></tr>'}</table></section>
<section class=card><h2>Recent preflight runs</h2><table>{pf_rows or '<tr><td class=sub>no runs yet</td></tr>'}</table></section>
<section class=card><h2>Ledger integrity</h2>{chain}</section>
</main></body></html>"""
    os.makedirs(os.path.dirname(DASHBOARD), exist_ok=True)
    with open(DASHBOARD, "w", encoding="utf-8") as f:
        f.write(page)
    print(f"  dashboard written: {rel(DASHBOARD)}")
    if args.open:
        import webbrowser
        webbrowser.open("file:///" + DASHBOARD.replace(os.sep, "/"))
    return 0


# ---------------------------------------------------------------- envs and runs

ENV_INDEX = r"""
import json, os, sys
sys.path.insert(0, os.getcwd())
from src import registry
out = {}
for name in registry.names():
    spec = registry.get(name)
    mod = spec.env.__module__.split(".")
    row = {"folder": "/".join(mod[:mod.index("envs") + 3]) if "envs" in mod else "", "verifier": None, "version": None}
    try:
        v = spec.verifier()
        row["verifier"], row["version"] = getattr(v, "name", None), getattr(v, "version", None)
    except Exception as e:
        row["error"] = f"{type(e).__name__}: {e}"[:200]
    out[name] = row
print(json.dumps(out))
"""


def env_index():
    """{env name: {folder, verifier, version}} from the registry, read in a child process."""
    sys.path.insert(0, ROOT)
    from tools.preflight import child_env
    out = subprocess.run([sys.executable, "-c", ENV_INDEX], cwd=ROOT, capture_output=True, text=True,
                         env=child_env(), timeout=300)
    if out.returncode:
        raise SystemExit("could not read the env registry:\n" + out.stderr[-1500:])
    return json.loads(out.stdout.strip().splitlines()[-1])


def folder_state(folder):
    """Committed tree SHA of a folder at HEAD, and its uncommitted files."""
    dirty = [line[3:] for line in git("status", "--porcelain", "--", folder).splitlines()]
    return git("rev-parse", f"HEAD:{folder}"), dirty


def area_tests(folder):
    """Test modules preflight runs when this folder changes, and the known failures it allows."""
    from tools import preflight as pf
    cfg = pf.load_json(pf.AREAS_FILE, {"areas": {}})
    areas, unmatched = pf.classify([("M", folder + "/__init__.py", folder + "/__init__.py")], cfg)
    modules, why = pf.select_tests(ROOT, areas, unmatched, cfg, [])
    known = set(pf.load_json(pf.BASELINE_FILE, {}).get("known_failures", {}))
    return modules, sorted(areas), known


def run_tests(modules):
    from tools import preflight as pf
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out_file = os.path.join(tmp, "result.json")
        proc = subprocess.run([sys.executable, "-c", pf.TEST_RUNNER, json.dumps(modules), out_file, pf.TEST_PATTERN],
                              cwd=ROOT, capture_output=True, text=True, env=pf.child_env(), timeout=1800)
        if not os.path.exists(out_file):
            raise SystemExit("tests did not run:\n" + proc.stderr[-1500:])
        return json.load(open(out_file, encoding="utf-8"))


def env_checks(name, info):
    """Run the env's checks. Returns (passed, summary dict)."""
    folder = info["folder"]
    build = os.path.join(ROOT, folder, "BUILD.json")
    if os.path.exists(build):                     # built with /create-environment: its stage checks
        code = subprocess.call([sys.executable, "-m", "tools.newenv", "check", name, "--keep-going"], cwd=ROOT)
        return code == 0, {"kind": "newenv stages", "recorded": True}     # newenv records the snap itself
    modules, areas, known = area_tests(folder)
    if not modules:
        return False, {"kind": "area tests", "why": f"no tests cover {folder}: add an area to tools/preflight_areas.json"}
    print(f"  running {'the whole suite' if modules == 'all' else str(len(modules)) + ' test modules'} "
          f"for areas {', '.join(areas) or '(none: whole suite)'} ...", flush=True)
    res = run_tests(modules)
    new = sorted(t for t in res["failed"] if t not in known)
    allowed = sorted(t for t in res["failed"] if t in known)
    return not new and res["run"] > 0, {"kind": "area tests", "areas": areas, "run": res["run"],
                                        "skipped": res["skipped"], "new_failures": new, "known_failures": allowed}


def record_env(name, info, summary):
    tree, dirty = folder_state(info["folder"])
    comps = {k: v for k, v in components().items() if k.startswith(info["folder"] + "/")}
    entry = append({"kind": "env", "id": name, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "folder": info["folder"], "tree": tree, "dirty_files": dirty[:30],
                    "verifier": {"name": info.get("verifier"), "version": info.get("version")},
                    "components": comps, "checks": summary, "snapshot": snapshot()})
    return entry


def cmd_snap(args):
    index = env_index()
    if args.env not in index:
        raise SystemExit(f"unknown env {args.env!r}; envs: {', '.join(index)}")
    info = index[args.env]
    tree, dirty = folder_state(info["folder"])
    if dirty and not args.allow_dirty:
        raise SystemExit(f"{info['folder']} has uncommitted changes; commit first so the snap is reproducible "
                         f"(or --allow-dirty): " + ", ".join(dirty[:6]))
    passed, summary = env_checks(args.env, info)
    if not passed:
        print(f"  NOT recorded: {args.env} did not pass its checks")
        print("  " + json.dumps(summary)[:800])
        return 1
    if summary.get("recorded"):
        return 0
    entry = record_env(args.env, info, summary)
    known = summary.get("known_failures") or []
    print(f"  env {args.env} checked and recorded (seq {entry['seq']}): tree {tree[:12]} at "
          f"{entry['snapshot']['git']['sha'][:12]}" + (f", {len(known)} known failure(s) allowed" if known else ""))
    return 0


def logged_run_files(items):
    seen = set()
    for e in items:
        if e["kind"] == "run":
            seen.update(e.get("files", {}).values())
    return seen


def summarize_runs(paths):
    """One summary per (folder, verifier, model, commit) group of trajectory files."""
    groups = {}
    for path in paths:
        try:
            t = json.load(open(path, encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        tr = t.get("tracking") or {}
        code = tr.get("code") or {}
        ver = tr.get("verifier") or {}
        key = (os.path.dirname(rel(path)), ver.get("name"), t.get("model_id"), code.get("commit"), code.get("dirty"))
        g = groups.setdefault(key, {"files": {}, "rewards": [], "n_error": 0, "tasks": set(), "groups": set(),
                                    "verifier": ver})
        g["files"][rel(path)] = sha256_file(path)[:16]
        g["tasks"].add(t.get("task_id"))
        g["groups"].add(tr.get("group_id"))
        if (t.get("grader") or {}).get("ok", True):
            g["rewards"].append((t.get("grader") or {}).get("reward") or 0.0)
        else:
            g["n_error"] += 1
    return groups


def record_runs(groups, index, source, command=None, env=None):
    by_verifier = {}
    for name, info in index.items():
        by_verifier.setdefault(info.get("verifier"), []).append(name)
    recorded = []
    for (folder, vname, model, commit, dirty), g in sorted(groups.items(), key=lambda kv: str(kv[0])):
        envs = by_verifier.get(vname, [])
        rewards = g["rewards"]
        recorded.append(append({
            "kind": "run", "id": hashlib.sha256(json.dumps(sorted(g["files"].values())).encode()).hexdigest()[:12],
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "source": source, "command": command or "",
            "env": env or " | ".join(envs) or "?",
            "folder": folder, "model": model, "code": {"commit": commit, "dirty": dirty},
            "verifier": g["verifier"], "n": len(g["files"]), "n_error": g["n_error"], "tasks": len(g["tasks"]),
            "mean_reward": round(sum(rewards) / len(rewards), 4) if rewards else None,
            "group_ids": sorted(x for x in g["groups"] if x)[:50], "files": g["files"]}))
    return recorded


def cmd_scan(args):
    """Log every trajectory under the folder that no run entry holds yet. Reads runs; never edits them."""
    folder = os.path.join(ROOT, args.folder)
    paths = sorted(glob.glob(os.path.join(folder, "**", "*.json"), recursive=True))
    seen = logged_run_files(entries())
    new = [p for p in paths if sha256_file(p)[:16] not in seen]
    if not new:
        print(f"  {len(paths)} trajectories in {args.folder}/, all already logged")
        return 0
    recorded = record_runs(summarize_runs(new), env_index(), "scan")
    for e in recorded:
        print(f"  run {e['id']} {e['env']}  {e['n']} episodes  mean {e['mean_reward']}  model {e['model']}  "
              f"code {str(e['code']['commit'])[:10]}{' +dirty' if e['code']['dirty'] else ''}")
    return 0


def cmd_run(args):
    """Run src.run, then log the trajectories it wrote. Costs money: it calls the model API."""
    rest = [a for a in args.rest if a != "--"]
    out = rest[rest.index("--out") + 1] if "--out" in rest else "runs"
    started = time.time()
    code = subprocess.call([sys.executable, "-m", "src.run", args.env, *rest], cwd=ROOT)
    paths = [p for p in glob.glob(os.path.join(ROOT, out, "**", "*.json"), recursive=True)
             if os.path.getmtime(p) >= started - 1]
    if not paths:
        print("  no trajectories written: nothing logged")
        return code or 1
    command = "python -m src.run " + " ".join([args.env, *rest])
    for e in record_runs(summarize_runs(paths), env_index(), "brownout run", command, env=args.env):
        print(f"  run {e['id']} logged (seq {e['seq']}): {e['n']} episodes, mean {e['mean_reward']}, "
              f"code {str(e['code']['commit'])[:10]}")
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("track")
    sub.add_parser("verify")
    p = sub.add_parser("dashboard")
    p.add_argument("--open", action="store_true")
    p = sub.add_parser("release")
    p.add_argument("version")
    p.add_argument("-m", "--message")
    p.add_argument("--attach", nargs="*", default=[], help="files to pin by sha256 (results, reports)")
    p.add_argument("--skip-preflight", action="store_true", help=argparse.SUPPRESS)
    p = sub.add_parser("research")
    p.add_argument("slug")
    p.add_argument("-m", "--message")
    p.add_argument("--status", choices=STATUSES)
    p.add_argument("--into", help="public version a promoted result went into")
    p.add_argument("--attach", nargs="*", default=[], help="files to pin by sha256 (runs, findings, notes)")
    p = sub.add_parser("snap", help="run an env's checks; record it only if they pass")
    p.add_argument("env")
    p.add_argument("--allow-dirty", action="store_true")
    p = sub.add_parser("scan", help="log trajectories not logged yet")
    p.add_argument("folder", nargs="?", default="runs")
    p = sub.add_parser("run", help="python -m src.run <env> ..., then log what it wrote (calls a model: costs money)")
    p.add_argument("env")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    args = ap.parse_args(argv)
    return {"track": cmd_track, "verify": cmd_verify, "dashboard": cmd_dashboard, "release": cmd_release,
            "research": cmd_research, "snap": cmd_snap, "scan": cmd_scan, "run": cmd_run}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
