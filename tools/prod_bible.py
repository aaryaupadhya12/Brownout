"""The production bible's checker and dashboard. Rules: PROD_BIBLE.md. Registry: configs/prod_cases.json.

    python tools/prod_bible.py check                 # working tree vs HEAD: is every case still there?
    python tools/prod_bible.py check --run-tests     # ...and do the cases' tests pass?
    python tools/prod_bible.py check --commit HEAD   # a commit vs its parent (--base REF to pick the base)
    python tools/prod_bible.py check --pushed        # HEAD vs where it forks from origin (the pre-push hook)
    python tools/prod_bible.py status                # one line per case
    python tools/prod_bible.py dashboard [--n 40] [--open]   # logs/prod/dashboard.html, built from git history
    python tools/prod_bible.py claude-hook           # Claude Code PreToolUse hook (reads the hook JSON on stdin)
    python tools/prod_bible.py git-guard             # Claude Code PreToolUse hook on Bash/PowerShell: rule 9
    python tools/prod_bible.py agy-hook              # the same two hooks for Antigravity (.agents/hooks.json)
    python tools/prod_bible.py install-agy-hooks     # write .agents/hooks.json (git-ignored), once per clone

A case is a production capability: its entry points ("path::Name", "path::Class.method", "path~text that must
appear", or a bare path), its tests, a version and a changelog. `check` fails when an entry point disappears,
a case is deleted from the registry, a version goes down, or entry points/tests are dropped without a version
bump. The dashboard reads the registry and the code at each commit with `git cat-file`, so its history can
always be rebuilt: nothing is stored outside git. Standard library only.
"""

import argparse
import ast
import html
import json
import os
import re
import subprocess
import sys
import time
import webbrowser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGISTRY = "configs/prod_cases.json"
STATUSES = ("live", "experimental", "retired")
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
CASE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")


# ---------------------------------------------------------------- reading files at a commit

class Repo:
    def __init__(self, root=None):
        self.root = root or ROOT
        self._cat = None

    def git(self, *args, check=False):
        out = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True)
        if check and out.returncode:
            raise SystemExit(f"git {' '.join(args)}: {out.stderr.strip()}")
        return out.stdout.strip() if out.returncode == 0 else ""

    def read(self, path, sha=None):
        """Text of `path` in the working tree (sha=None) or at a commit; None if it does not exist."""
        if sha is None:
            full = os.path.join(self.root, path)
            if not os.path.isfile(full):
                return None
            with open(full, encoding="utf-8", errors="replace") as f:
                return f.read()
        if self._cat is None:
            self._cat = subprocess.Popen(["git", "cat-file", "--batch"], cwd=self.root,
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self._cat.stdin.write(f"{sha}:{path}\n".encode())
        self._cat.stdin.flush()
        header = self._cat.stdout.readline().decode().split()
        if len(header) != 3 or header[1] != "blob":
            return None
        data = self._cat.stdout.read(int(header[2]))
        self._cat.stdout.read(1)
        return data.decode("utf-8", errors="replace")

    def close(self):
        if self._cat:
            self._cat.stdin.close()
            self._cat.stdout.close()
            self._cat.wait()
            self._cat = None

    def registry(self, sha=None):
        text = self.read(REGISTRY, sha)
        return json.loads(text) if text else None


# ---------------------------------------------------------------- one case

def parse_entry(entry):
    """'a.py::X.y' -> (a.py, 'symbol', 'X.y');  'a.sh~text' -> (a.sh, 'text', 'text');  'a' -> (a, 'file', None)"""
    if "::" in entry:
        path, name = entry.split("::", 1)
        return path, "symbol", name
    if "~" in entry:
        path, text = entry.split("~", 1)
        return path, "text", text
    return entry, "file", None


def has_symbol(source, dotted):
    """True if `dotted` (Name or Class.method) is defined at that level: def, class or assignment."""
    body = ast.parse(source).body
    for part in dotted.split("."):
        found = None
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == part:
                found = node
            elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == part for t in node.targets):
                found = node
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == part:
                found = node
        if found is None:
            return False
        body = getattr(found, "body", [])
    return True


def entry_problem(entry, read):
    """None if the entry point exists; otherwise what is wrong. `read(path)` returns text or None."""
    path, kind, what = parse_entry(entry)
    text = read(path)
    if text is None:
        return f"{path} is missing"
    if kind == "text" and what not in text:
        return f"{path} no longer contains {what!r}"
    if kind == "symbol":
        try:
            if not has_symbol(text, what):
                return f"{path} no longer defines {what}"
        except SyntaxError as e:
            return f"{path} does not parse (line {e.lineno})"
    return None


def case_problems(case, read):
    if case.get("status") == "retired":
        return []
    out = [p for p in (entry_problem(e, read) for e in case.get("entry", [])) if p]
    out += [f"test file {t} is missing" for t in case.get("tests", []) if read(t) is None]
    return out


def validate(reg):
    """Schema problems in a registry (list of strings)."""
    out, seen = [], set()
    for i, c in enumerate(reg.get("cases", [])):
        cid = c.get("id", f"#{i}")
        if not CASE_ID.match(str(c.get("id", ""))):
            out.append(f"{cid}: id must be lowercase letters, digits and dashes")
        if cid in seen:
            out.append(f"{cid}: duplicate id")
        seen.add(cid)
        if c.get("status") not in STATUSES:
            out.append(f"{cid}: status must be one of {', '.join(STATUSES)}")
        if not SEMVER.match(str(c.get("version", ""))):
            out.append(f"{cid}: version must be x.y.z")
        log = c.get("changelog") or []
        if not log or log[-1].get("version") != c.get("version"):
            out.append(f"{cid}: the last changelog entry must be for version {c.get('version')}")
        if c.get("status") == "retired" and not c.get("retired_reason"):
            out.append(f"{cid}: a retired case needs retired_reason (and replaced_by if something replaced it)")
        if c.get("status") != "retired" and not c.get("entry"):
            out.append(f"{cid}: needs at least one entry point")
        if c.get("status") == "live" and not c.get("tests"):
            out.append(f"{cid}: a live case needs at least one test file")
    return out


def version_key(v):
    m = SEMVER.match(str(v))
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def compare(base, head, changed=()):
    """(failures, warnings) going from registry `base` to `head`. `changed`: files changed in between."""
    fails, warns = [], []
    if not base:
        return fails, warns
    now = {c["id"]: c for c in head.get("cases", [])}
    for old in base.get("cases", []):
        cid = old["id"]
        new = now.get(cid)
        if new is None:
            fails.append(f"{cid}: deleted from the registry. Cases are never deleted: set status \"retired\" "
                         f"with retired_reason (PROD_BIBLE.md rule 3)")
            continue
        ov, nv = version_key(old.get("version")), version_key(new.get("version"))
        if nv < ov:
            fails.append(f"{cid}: version went down ({old.get('version')} -> {new.get('version')})")
        dropped = [e for e in old.get("entry", []) if e not in new.get("entry", [])]
        dropped_tests = [t for t in old.get("tests", []) if t not in new.get("tests", [])]
        if (dropped or dropped_tests) and nv == ov and new.get("status") != "retired":
            fails.append(f"{cid}: dropped {', '.join(dropped + dropped_tests)} without a version bump and "
                         f"changelog line (rule 4)")
        files = {parse_entry(e)[0] for e in old.get("entry", [])}
        touched = sorted(files & set(changed))
        if touched and nv == ov and new.get("status") != "retired":
            warns.append(f"{cid}: {', '.join(touched)} changed but version stays {new.get('version')} "
                         f"(fine for a fix; bump it if behaviour changed)")
    return fails, warns


# ---------------------------------------------------------------- commands

def changed_files(repo, base, head):
    if head is None:                                     # working tree vs base
        names = repo.git("diff", "--name-only", base or "HEAD").splitlines()
        names += repo.git("ls-files", "--others", "--exclude-standard").splitlines()
        return names
    return repo.git("diff", "--name-only", base, head).splitlines() if base else []


def default_base(repo):
    for ref in ("origin/HEAD", "origin/main", "origin/dev"):
        sha = repo.git("merge-base", "HEAD", ref)
        if sha:
            return sha
    return repo.git("rev-parse", "HEAD~1") or None


def run_check(repo, head=None, base="HEAD", run_tests=False, quiet=False):
    """Returns (exit code, lines). head=None means the working tree."""
    lines, fails = [], []
    reg = repo.registry(head)
    if reg is None:
        return 2, [f"FAIL: no {REGISTRY} at {head or 'the working tree'}"]
    base_sha = repo.git("rev-parse", "--verify", "--quiet", base) if base else ""
    base_reg = repo.registry(base_sha) if base_sha else None
    fails += [f"registry: {p}" for p in validate(reg)]
    read = lambda p: repo.read(p, head)                 # noqa: E731
    for case in reg.get("cases", []):
        probs = case_problems(case, read)
        fails += [f"{case.get('id')}: {p}" for p in probs]
        if not quiet:
            mark = "ok" if not probs else "BROKEN"
            mark = "retired" if case.get("status") == "retired" else mark
            lines.append(f"  [{mark:^7}] {case.get('id'):<22} v{case.get('version'):<8} {case.get('status')}")
    f2, warns = compare(base_reg, reg, changed_files(repo, base_sha or None, head))
    fails += f2
    if run_tests and not fails:
        mods = sorted({t[:-3].replace("/", ".") for c in reg["cases"] if c.get("status") != "retired"
                       for t in c.get("tests", []) if t.endswith(".py")})
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}     # as preflight.child_env
        res = subprocess.run([sys.executable, "-m", "unittest", *mods], cwd=repo.root, capture_output=True, text=True,
                             env=env)
        summary = [l for l in res.stderr.splitlines() if l.startswith(("Ran ", "OK", "FAILED"))]
        lines.append("  tests: " + " ".join(summary))
        if res.returncode:
            fails.append("tests failed: " + " ".join(summary))
    lines += [f"  WARN: {w}" for w in warns] + [f"  FAIL: {f}" for f in fails]
    where = head or "working tree"
    lines.append(f"  prod bible: {len(reg.get('cases', []))} cases at {where}"
                 + (f" vs {base_sha[:8]}" if base_sha else "") + (": BLOCKED" if fails else ": ok"))
    return (2 if fails else 0), lines


def cmd_check(a, repo):
    if a.pushed:
        head, base = "HEAD", default_base(repo)
    elif a.commit:
        head = repo.git("rev-parse", a.commit, check=True)
        base = a.base or repo.git("rev-parse", "--verify", "--quiet", f"{head}~1")
    else:
        head, base = None, a.base or "HEAD"
    code, lines = run_check(repo, head, base, a.run_tests)
    print("\n".join(lines))
    return code


def cmd_status(a, repo):
    code, lines = run_check(repo, None, "HEAD")
    print("\n".join(lines))
    print(f"  rules: PROD_BIBLE.md   registry: {REGISTRY}   dashboard: python tools/prod_bible.py dashboard --open")
    return code


# ---------------------------------------------------------------- dashboard

def history(repo, n):
    """[(sha, short, date, subject, changed files)] newest first."""
    out = repo.git("log", f"-n{n}", "--name-only", "--date=short", "--format=@@%H\t%h\t%ad\t%s")
    commits = []
    for block in out.split("@@")[1:]:
        head, *files = block.strip("\n").split("\n")
        sha, short, date, subject = (head.split("\t") + ["", "", "", ""])[:4]
        commits.append((sha, short, date, subject, {f for f in files if f}))
    return commits


def cell(case, read, changed):
    if case is None:
        return "absent", "", "not registered yet"
    if case.get("status") == "retired":
        return "retired", case.get("version", ""), case.get("retired_reason", "retired")
    probs = case_problems(case, read)
    touched = bool({parse_entry(e)[0] for e in case.get("entry", [])} & changed)
    kind = "broken" if probs else ("exp" if case.get("status") == "experimental" else "ok")
    return kind, case.get("version", "") + (" •" if touched else ""), "; ".join(probs) or case.get("status", "")


def cmd_dashboard(a, repo):
    commits = history(repo, a.n)
    now = repo.registry() or {"cases": []}
    columns = [("now", "working tree", "", "uncommitted", set(changed_files(repo, "HEAD", None)))] + \
              [(sha, short, date, subj, files) for sha, short, date, subj, files in commits]
    regs = {sha: (now if sha == "now" else repo.registry(sha)) for sha, *_ in columns}
    order = [c["id"] for c in now.get("cases", [])]
    for sha, *_ in columns:
        for c in (regs[sha] or {}).get("cases", []):
            if c["id"] not in order:
                order.append(c["id"])                    # deleted later: still shown, so it is never lost

    ids_at = [{c["id"] for c in (regs[sha] or {}).get("cases", [])} for sha, *_ in columns]
    rows = []
    for cid in order:
        tds = []
        for i, (sha, short, date, subj, files) in enumerate(columns):
            reg = regs[sha]
            case = next((c for c in (reg or {}).get("cases", []) if c["id"] == cid), None)
            if reg is None:
                tds.append('<td class="none" title="no registry at this commit">·</td>')
                continue
            if case is None and any(cid in ids for ids in ids_at[i + 1:]):   # existed in an older commit
                tds.append('<td class="broken" title="deleted from the registry">deleted</td>')
                continue
            read = (lambda p, s=sha: repo.read(p, None if s == "now" else s))
            kind, text, tip = cell(case, read, files)
            tds.append(f'<td class="{kind}" title="{html.escape(tip)}">{html.escape(text)}</td>')
        cur = next((c for c in now.get("cases", []) if c["id"] == cid), {})
        rows.append(f'<tr><th><a href="#{cid}">{cid}</a><div class="sub">{html.escape(cur.get("title", "deleted"))}</div></th>'
                    + "".join(tds) + "</tr>")
    heads = "".join(f'<th title="{html.escape(subj)}"><code>{html.escape(short)}</code><div class="sub">{date}</div></th>'
                    for _, short, date, subj, _ in columns)

    code, lines = run_check(repo, None, "HEAD")
    cards = []
    for c in now.get("cases", []):
        read = lambda p: repo.read(p)                    # noqa: E731
        ents = "".join(f'<li class="{"bad" if entry_problem(e, read) else "good"}"><code>{html.escape(e)}</code></li>'
                       for e in c.get("entry", []))
        log = "".join(f"<li><b>{html.escape(x.get('version', ''))}</b> {html.escape(x.get('date', ''))}: "
                      f"{html.escape(x.get('note', ''))}</li>" for x in reversed(c.get("changelog", [])))
        cards.append(f"""<section class="card" id="{c['id']}"><h3>{html.escape(c['id'])} <span class="badge {c.get('status')}">
{c.get('status')}</span> <span class="v">v{html.escape(c.get('version', ''))}</span></h3>
<p>{html.escape(c.get('title', ''))}</p><p class="sub">{html.escape(c.get('why', ''))}</p>
<div class="cols"><div><h4>Entry points</h4><ul>{ents}</ul></div>
<div><h4>Proof</h4><ul>{''.join(f'<li><code>{html.escape(t)}</code></li>' for t in c.get('tests', []))}</ul>
<p><code>{html.escape(c.get('run', ''))}</code></p><p class="sub">docs: {html.escape(c.get('docs', '-'))}</p></div>
<div><h4>Changelog</h4><ul>{log}</ul></div></div></section>""")

    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Brownout prod bible</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>
:root{{color-scheme:light dark;--bg:#fbfaf8;--panel:#fff;--ink:#1d1d1b;--muted:#6b6862;--line:#e4e1db;--code:#f2efe9;
--ok:#e3f1e6;--okt:#1f6b33;--exp:#fbf0d9;--expt:#8a5a00;--bad:#fbe2de;--badt:#9b2a1f;--ret:#ecebe8;--rett:#6b6862}}
@media (prefers-color-scheme:dark){{:root{{--bg:#161614;--panel:#1f1f1c;--ink:#ecebe7;--muted:#a29f97;--line:#34332f;--code:#2a2925;
--ok:#1c3323;--okt:#8fd6a1;--exp:#3a2f14;--expt:#f0c56b;--bad:#3d1e1a;--badt:#f3a196;--ret:#2a2926;--rett:#a29f97}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,"Segoe UI",sans-serif}}
main{{max-width:1400px;margin:0 auto;padding:28px 24px 60px}} h1{{margin:0 0 4px;font-size:26px}}
.sub{{color:var(--muted);font-size:12px;font-weight:400}} code{{font:12px ui-monospace,Consolas,monospace;background:var(--code);padding:1px 4px;border-radius:4px}}
.result{{padding:10px 14px;border-radius:8px;margin:16px 0;font-weight:600}} .result.ok{{background:var(--ok);color:var(--okt)}}
.result.bad{{background:var(--bad);color:var(--badt)}} pre{{white-space:pre-wrap;font-size:12px;margin:6px 0 0;font-weight:400}}
.wrap{{overflow-x:auto;border:1px solid var(--line);border-radius:10px;background:var(--panel)}}
table{{border-collapse:collapse;font-size:12px}} th,td{{border-bottom:1px solid var(--line);padding:6px 8px;text-align:center;white-space:nowrap}}
tbody th{{text-align:left;position:sticky;left:0;background:var(--panel);min-width:200px}} thead th{{background:var(--code)}}
td.ok{{background:var(--ok);color:var(--okt)}} td.exp{{background:var(--exp);color:var(--expt)}} td.broken{{background:var(--bad);color:var(--badt);font-weight:600}}
td.retired{{background:var(--ret);color:var(--rett)}} td.absent,td.none{{color:var(--muted)}}
.legend span{{display:inline-block;padding:1px 8px;border-radius:999px;margin-right:6px;font-size:12px}}
.card{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 18px;margin:14px 0}}
.card h3{{margin:0}} .v{{color:var(--muted);font-weight:400}} .cols{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px}}
h4{{margin:8px 0 4px;font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}} ul{{margin:0;padding-left:18px}}
li.good::marker{{content:"✓ ";color:var(--okt)}} li.bad::marker{{content:"✗ ";color:var(--badt)}}
.badge{{font-size:11px;padding:1px 8px;border-radius:999px;vertical-align:middle}} .badge.live{{background:var(--ok);color:var(--okt)}}
.badge.experimental{{background:var(--exp);color:var(--expt)}} .badge.retired{{background:var(--ret);color:var(--rett)}}
</style></head><body><main>
<h1>Brownout production bible</h1>
<div class="sub">Rules: PROD_BIBLE.md · registry: {REGISTRY} · built {time.strftime('%Y-%m-%d %H:%M')} at
<code>{html.escape(repo.git('rev-parse', '--short', 'HEAD') or '?')}</code> on <code>{html.escape(repo.git('branch', '--show-current') or '?')}</code>.
Rebuilt by the post-commit hook; by hand: <code>python tools/prod_bible.py dashboard --open</code></div>
<div class="result {'bad' if code else 'ok'}">{'BLOCKED: fix before pushing' if code else 'All cases present'}<pre>{html.escape(chr(10).join(lines))}</pre></div>
<p class="legend"><span class="ok" style="background:var(--ok);color:var(--okt)">live, ok</span><span style="background:var(--exp);color:var(--expt)">experimental</span>
<span style="background:var(--bad);color:var(--badt)">broken / deleted</span><span style="background:var(--ret);color:var(--rett)">retired</span>
• = the case's files changed in that commit. Hover a cell for details.</p>
<div class="wrap"><table><thead><tr><th>case</th>{heads}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<h2>Cases</h2>{''.join(cards)}
</main></body></html>"""
    out = os.path.join(repo.root, "logs", "prod", "dashboard.html")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    print(f"  prod dashboard: {out} ({len(order)} cases x {len(columns)} columns){' - BLOCKED' if code else ''}")
    if a.open:
        webbrowser.open("file:///" + out.replace("\\", "/"))
    return 0


def cmd_post_commit(a, repo):
    """Git post-commit: check the new commit, rebuild the dashboard. Never fails (the commit already exists)."""
    try:
        code, lines = run_check(repo, "HEAD", repo.git("rev-parse", "--verify", "--quiet", "HEAD~1"), quiet=True)
        print(lines[-1] if not code else "\n".join(lines))
        cmd_dashboard(argparse.Namespace(n=40, open=False), repo)
    except Exception as e:                              # a hook must never break a commit
        print(f"  prod bible: post-commit skipped ({e})")
    return 0


# ---------------------------------------------------------------- Claude Code hook

def after_edit(tool, inp, current):
    """The file's text after this tool call, or None if it cannot be worked out."""
    if tool == "Write":
        return inp.get("content")
    if current is None:
        return None
    edits = inp.get("edits") if tool == "MultiEdit" else [inp]
    text = current
    for e in edits or []:
        old, new = e.get("old_string", ""), e.get("new_string", "")
        if old and old in text:
            text = text.replace(old, new) if e.get("replace_all") else text.replace(old, new, 1)
    return text


def claude_hook(payload, repo):
    """Hook output (dict) for a PreToolUse payload, or None when the file belongs to no case."""
    inp = payload.get("tool_input") or {}
    path = inp.get("file_path") or inp.get("notebook_path")
    if not path:
        return None
    rel = os.path.relpath(os.path.abspath(path), repo.root).replace("\\", "/")
    if rel.startswith(".."):
        return None
    reg = repo.registry() or {}
    norm = os.path.normcase
    hits = [c for c in reg.get("cases", []) if c.get("status") != "retired" and
            any(norm(parse_entry(e)[0]) == norm(rel) for e in c.get("entry", []) + c.get("tests", []))]
    if not hits:
        return None
    current = repo.read(rel)
    after = after_edit(payload.get("tool_name"), inp, current)
    lost = []
    if after is not None:
        for c in hits:
            for e in c.get("entry", []):
                if norm(parse_entry(e)[0]) == norm(rel) and entry_problem(e, lambda p: after if norm(p) == norm(rel) else repo.read(p)):
                    lost.append(f"{c['id']}: {e}")
    names = ", ".join(f"{c['id']} v{c.get('version')} ({c.get('status')})" for c in hits)
    context = (f"PROD BIBLE: {rel} belongs to production case(s) {names} in {REGISTRY}. Rules (PROD_BIBLE.md): "
               "extend, don't rewrite; never remove a registered entry point or test without the user's OK, a "
               "version bump and a changelog line in the registry; run the case's tests before saying it works: "
               + "; ".join(f"{c['id']}: {c.get('run', '')}" for c in hits))
    out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": context}}
    if lost:
        out["hookSpecificOutput"]["permissionDecision"] = "ask"
        out["hookSpecificOutput"]["permissionDecisionReason"] = (
            "This edit removes registered production entry point(s): " + "; ".join(lost)
            + ". PROD_BIBLE.md rule 2: approve only if you want them gone (then retire or re-version the case).")
    return out


def read_payload():
    """The hook payload on stdin, read as UTF-8 (Windows would otherwise decode it with the ANSI code page)."""
    raw = getattr(sys.stdin, "buffer", None)
    return json.loads(raw.read().decode("utf-8")) if raw is not None else json.load(sys.stdin)


def monitor_log(repo, agent, payload, decision="allow", reason=""):
    """Append this hook call to the agent monitor's log (tools/agent_monitor.py). Never raises: logging must not
    change what a hook decides."""
    try:
        try:
            from tools import agent_monitor
        except ImportError:
            import agent_monitor
        if agent == "antigravity":
            p = from_antigravity(payload) or {}
            tool, session = (payload.get("toolCall") or {}).get("name") or "?", payload.get("conversationId")
        else:
            p, tool, session = payload, payload.get("tool_name") or "?", payload.get("session_id")
        agent_monitor.record(repo.root, agent, tool, p.get("tool_input") or {}, session, decision, reason)
    except Exception:
        pass


def claude_decision(out):
    spec = (out or {}).get("hookSpecificOutput") or {}
    return spec.get("permissionDecision") or "allow", spec.get("permissionDecisionReason", "")


def cmd_claude_hook(a, repo):
    try:
        payload = read_payload()
        out = claude_hook(payload, repo)
    except Exception:                                    # fail open: a broken hook must not block editing
        return 0
    monitor_log(repo, "claude-code", payload, *claude_decision(out))
    if out:
        print(json.dumps(out))
    return 0


# ---------------------------------------------------------------- rule 9: Claude stays off dev and main

PROTECTED = ("main", "dev")
SEGMENT = re.compile(r"&&|\|\||[;|\n]")
GIT_GLOBAL_WITH_VALUE = ("-C", "-c", "--git-dir", "--work-tree", "--namespace")
ON_CURRENT_BRANCH = ("commit", "merge", "rebase", "reset", "cherry-pick", "revert", "am", "pull")


def words(segment):
    """Shell words of one command (Bash or PowerShell), quotes stripped, Windows paths kept."""
    try:
        import shlex
        parts = shlex.split(segment, posix=False)
    except ValueError:
        parts = segment.split()
    return [w[1:-1] if len(w) > 1 and w[0] == w[-1] and w[0] in "'\"" else w for w in parts]


def branch_name(ref):
    ref = ref.lstrip("+")
    for prefix in ("refs/heads/", "heads/"):
        if ref.startswith(prefix):
            ref = ref[len(prefix):]
    return ref


def current_branch(cwd):
    try:
        out = subprocess.run(["git", "-C", cwd or ".", "rev-parse", "--abbrev-ref", "HEAD"],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


CLAUDE_BRANCH = "aarya/"                                  # rule 9: Claude Code's branches, the only ones it may push
PUSH_OPTIONS_DENIED = ("--all", "--mirror", "--tags", "--follow-tags", "--delete", "-d", "--prune", "--no-verify",
                       "-o", "--push-option", "--repo", "--receive-pack", "--exec")


def push_violation(args, agent):
    """Why this `git push` breaks rule 9, or None. Claude Code may push a named aarya/<topic> branch, nothing else:
    no force, no deletes, no tags, no bare `git push` (its upstream could be dev). Other agents never push."""
    if agent != "claude-code":
        return "only Claude Code pushes, and only its own aarya/<topic> branches; the user pushes everything else"
    for a in args:
        if a.startswith("-") and (a.split("=")[0] in PUSH_OPTIONS_DENIED or a.startswith("--force") or
                                  (not a.startswith("--") and "f" in a[1:])):
            return f"`git push {a}` is not allowed (no force, delete, tags, --all/--mirror or skipping hooks)"
    pos = [a for a in args if not a.startswith("-")]
    if len(pos) < 2:
        return f"name the branch: `git push -u origin {CLAUDE_BRANCH}<topic>`"
    for spec in pos[1:]:
        src, _, dst = spec.partition(":")
        dst = branch_name(dst or src)
        if spec.startswith("+") or not src or not dst.startswith(CLAUDE_BRANCH) or dst in PROTECTED:
            return f"pushes {spec}: Claude Code pushes only to its own {CLAUDE_BRANCH}<topic> branches"
    return None


def git_violation(argv, cwd, branch_of=current_branch, agent=None):
    """Why a git/gh command breaks rule 9, or None. argv starts at the program name. agent is 'claude-code' only
    for Claude Code's own hook; anything else gets the stricter rules."""
    prog = os.path.basename(argv[0]).lower().removesuffix(".exe")
    if prog == "gh":
        if argv[1:2] == ["pr"] and argv[2:3] and argv[2] in ("create", "merge"):
            return "only the user opens and merges pull requests"
        return None
    if prog != "git":
        return None
    i = 1
    while i < len(argv) and argv[i].startswith("-"):           # git -C DIR -c k=v --no-pager ...
        opt = argv[i]
        if opt in GIT_GLOBAL_WITH_VALUE and i + 1 < len(argv):
            if opt == "-C":
                cwd = argv[i + 1] if os.path.isabs(argv[i + 1]) else os.path.join(cwd or ".", argv[i + 1])
            i += 1
        i += 1
    if i >= len(argv):
        return None
    sub, args = argv[i], argv[i + 1:]
    flags = [a for a in args if a.startswith("-")]
    here = lambda: branch_name(branch_of(cwd))
    if sub == "push":
        return push_violation(args, agent)
    if sub == "pull":                                       # CICD_BIBLE.md rule 1: look before you merge
        return ("agents do not `git pull`: `git fetch`, run `python tools/cicd_gate.py incoming <ref>`, "
                "show the user anything it flags, then `git merge <ref>`")
    if sub in ON_CURRENT_BRANCH:
        b = here()
        return f"`git {sub}` on {b}" if b in PROTECTED else None
    if sub in ("checkout", "switch"):
        if "--" in args:
            return None                                          # restoring files, not moving the branch
        new = {"-b", "-B", "-c", "-C", "--orphan"}
        for k, a in enumerate(args):
            if a in new:
                name = args[k + 1] if k + 1 < len(args) else ""
                return f"creates or resets {name}" if branch_name(name) in PROTECTED else None
        pos = [a for a in args if not a.startswith("-")]
        if pos and branch_name(pos[0]) in PROTECTED:
            return f"checks out {pos[0]}"
        return None
    if sub == "branch":
        if any(f in ("-d", "-D", "--delete") for f in flags):
            return "never delete a branch"
        if any(f in ("-f", "--force", "-m", "-M", "--move", "-c", "-C", "--copy") for f in flags) and \
                any(branch_name(a) in PROTECTED for a in args if not a.startswith("-")):
            return "moves or overwrites a protected branch"
        return None
    if sub == "update-ref" and any(a in (f"refs/heads/{b}" for b in PROTECTED) for a in args):
        return "rewrites a protected branch ref"
    return None


def git_guard(payload, branch_of=current_branch, agent=None):
    """Hook output denying a Bash/PowerShell command that would change dev or main (rule 9), or None."""
    command = (payload.get("tool_input") or {}).get("command") or ""
    cwd = payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or ROOT
    for segment in SEGMENT.split(command):
        if WAIVER.search(segment):
            return deny("only the user can waive the CI/CD gate (CICD_BIBLE.md); agents never set "
                        "BROWNOUT_GATE_WAIVER", segment)
        argv = words(segment.strip().lstrip("&").strip())
        while argv and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", argv[0]):  # FOO=bar git ...
            argv = argv[1:]
        if not argv:
            continue
        why = git_violation(argv, cwd, branch_of, agent)
        if why:
            return deny(why, segment)
    return None


WAIVER = re.compile(r"(^|[\s;&|:$])BROWNOUT_GATE_WAIVER\s*=")


def deny(why, segment):
    """The PreToolUse output that blocks one command segment, with the rule it broke."""
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": (
            f"PROD_BIBLE.md rule 9: {why}. dev and main belong to the user. Claude Code commits on "
            f"{CLAUDE_BRANCH}<topic> and may push only those; Antigravity commits on antigravity/<topic> and "
            "does not push. Only the user opens and merges pull requests (weekly into dev, a stable release "
            "every Saturday). Blocked: " + segment.strip()[:200])}}


# ---------------------------------------------------------------- Antigravity (the research-side agent)

PATH_KEYS = ("targetfile", "absolutepath", "filepath", "file_path", "path")
CONTENT_KEYS = ("codecontent", "content")


def from_antigravity(payload):
    """An Antigravity hook payload (camelCase, toolCall.args) in Claude Code's shape, or None if it isn't one.
    Antigravity's edit tools are named edit_file / write_file / write_to_file with undocumented argument keys,
    so keys are matched loosely: a full-file write is checked like Write; a partial edit, whose result can't
    be worked out, only gets the case lookup (no block)."""
    call = payload.get("toolCall")
    if not isinstance(call, dict):
        return None
    args = {str(k).lower(): v for k, v in (call.get("args") or {}).items()}
    inp, tool = {}, "Edit"
    command = args.get("commandline") or args.get("command")
    if isinstance(command, str):
        inp["command"], tool = command, "Bash"
    else:
        path = next((args[k] for k in PATH_KEYS if isinstance(args.get(k), str)), None)
        if path:
            inp["file_path"] = path
        content = next((args[k] for k in CONTENT_KEYS if isinstance(args.get(k), str)), None)
        if content is not None and "write" in str(call.get("name", "")).lower():
            inp["content"], tool = content, "Write"
    return {"tool_name": tool, "tool_input": inp, "cwd": payload.get("cwd")}


def to_antigravity(out):
    """A Claude Code hook result as Antigravity's PreToolUse output: {decision, reason}, or {decision: allow}
    when no rule is broken (stated explicitly; Antigravity's default for a workspace hook is the same)."""
    spec = (out or {}).get("hookSpecificOutput") or {}
    if spec.get("permissionDecision") in ("deny", "ask"):
        return {"decision": spec["permissionDecision"], "reason": spec.get("permissionDecisionReason", "")}
    return {"decision": "allow"}


def agy_hook(payload, repo, branch_of=current_branch):
    p = from_antigravity(payload)
    if p is None:
        return {"decision": "allow"}
    if p["tool_name"] == "Bash":
        return to_antigravity(git_guard(p, branch_of, agent="antigravity"))
    return to_antigravity(claude_hook(p, repo))


AGY_TOOLS = ("run_command", "edit_file", "write_file", "write_to_file", "replace_file_content",
             "multi_replace_file_content")


def agy_hooks_config():
    """.agents/hooks.json for Antigravity. `.agents` is git-ignored (local agent config), so this function is
    the tracked source; one group per tool name because the docs are unclear on matcher alternation."""
    handler = {"type": "command", "command": "python ../tools/prod_bible.py agy-hook", "timeout": 20}
    return {"prod-bible": {"PreToolUse": [{"matcher": t, "hooks": [handler]} for t in AGY_TOOLS]}}


def install_agy_hooks(root):
    """Write or update the prod-bible hook in <root>/.agents/hooks.json, keeping any other named hooks."""
    path = os.path.join(root, ".agents", "hooks.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, encoding="utf-8") as f:
            config = json.load(f)
    except FileNotFoundError:
        config = {}
    config.update(agy_hooks_config())
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(config, f, indent=2)
        f.write("\n")
    return path


def cmd_install_agy_hooks(a, repo):
    print(f"  Antigravity hooks: {install_agy_hooks(repo.root)} (restart Antigravity to load them)")
    return 0


def cmd_agy_hook(a, repo):
    try:
        payload = read_payload()
        out = agy_hook(payload, repo)
    except Exception:                                    # fail open, like the Claude Code hooks
        payload, out = None, {"decision": "allow"}
    if isinstance(payload, dict):
        monitor_log(repo, "antigravity", payload, out.get("decision", "allow"), out.get("reason", ""))
    print(json.dumps(out))                               # Antigravity expects JSON on stdout with a decision
    return 0


def cmd_git_guard(a, repo):
    try:
        payload = read_payload()
        out = git_guard(payload, agent="claude-code")
    except Exception:                                    # fail open on a broken payload; the rule still binds Claude
        return 0
    monitor_log(repo, "claude-code", payload, *claude_decision(out))
    if out:
        print(json.dumps(out))
    return 0


def main(argv=None, repo=None):
    p = argparse.ArgumentParser(prog="prod_bible", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("check")
    s.add_argument("--commit")
    s.add_argument("--base")
    s.add_argument("--pushed", action="store_true")
    s.add_argument("--run-tests", action="store_true")
    sub.add_parser("status")
    s = sub.add_parser("dashboard")
    s.add_argument("--n", type=int, default=40)
    s.add_argument("--open", action="store_true")
    sub.add_parser("post-commit")
    sub.add_parser("claude-hook")
    sub.add_parser("git-guard")
    sub.add_parser("agy-hook")
    sub.add_parser("install-agy-hooks")
    a = p.parse_args(argv)
    repo = repo or Repo()
    try:
        return {"check": cmd_check, "status": cmd_status, "dashboard": cmd_dashboard, "post-commit": cmd_post_commit,
                "claude-hook": cmd_claude_hook, "git-guard": cmd_git_guard, "agy-hook": cmd_agy_hook,
                "install-agy-hooks": cmd_install_agy_hooks}[a.cmd](a, repo)
    finally:
        repo.close()


if __name__ == "__main__":
    sys.exit(main())
