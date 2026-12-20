"""The CI/CD gate (CICD_BIBLE.md): what must pass before anything is pulled into or pushed out of Brownout.

    python tools/cicd_gate.py sync                  # on par with Antigravity: its branches, overlapping files, alerts
    python tools/cicd_gate.py incoming origin/dev   # BEFORE a pull or merge: what that ref would bring in, flagged
    python tools/cicd_gate.py security              # scan this branch's changes vs its base for secrets and risky edits
    python tools/cicd_gate.py pr-template           # write Docs/prs/<branch>.md, prefilled; fill in every TODO
    python tools/cicd_gate.py pr                    # check that PR description
    python tools/cicd_gate.py check                 # everything a push needs; exit 1 if anything blocks
    (pre-push)                                      # .githooks/pre-push runs the same per pushed branch, for anyone

Exit codes: 0 pass, 1 blocked, 3 needs a human to review (incoming only). The base is origin/dev (else origin/main,
dev, main). A push of a branch needs a committed Docs/prs/<branch, / as __>.md that names every changed production
case, pastes the test result, acknowledges every sensitive file and risky line by path, and says what Antigravity
changed in the same files. Only the user can waive the gate: BROWNOUT_GATE_WAIVER="reason" git push (logged to
logs/cicd/waivers.jsonl; the agents' git-guard denies setting it). Standard library only.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZERO = "0" * 40
BASES = ("origin/dev", "origin/main", "dev", "main")
PR_DIR = "Docs/prs"
SECTIONS = ("Summary", "Production cases", "Tests", "Security", "Antigravity sync", "Not verified", "Rollback")
BIG_FILE = 5_000_000

# Never committed: blocks the push.
FORBIDDEN = [(re.compile(p, re.I), why) for p, why in [
    (r"(^|/)\.env$|(^|/)\.env\.(?!example$|sample$|template$)[^/]*$", "an .env file (secrets)"),
    (r"\.(pem|key|p12|pfx)$|(^|/)id_(rsa|ed25519|ecdsa)[^/]*$", "a private key"),
    (r"(^|/)credentials[^/]*\.json$|(^|/)\.claude/settings\.local\.json$", "local credentials or settings"),
    (r"^runs/|^logs/|^\.agents/", "a git-ignored local folder (runs are records; logs hold commands; .agents is local config)"),
]]
# High-confidence secrets in an added line: blocks the push.
SECRETS = [re.compile(p) for p in [                      # at least as strict as preflight's SECRET_PATTERNS
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----", r"\b(?:sk|rk)-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}",
    r"\bgh[pousr]_[A-Za-z0-9]{20,}", r"\bgithub_pat_[A-Za-z0-9_]{20,}", r"\bhf_[A-Za-z0-9]{20,}",
    r"\bwandb_v1_[A-Za-z0-9]{10,}", r"\bxox[abpr]-[A-Za-z0-9-]{20,}", r"\bAKIA[0-9A-Z]{16}\b",
    r"(?i)(api_?key|secret|token|password)\w*\s*[:=]\s*[\"']?[A-Za-z0-9_\-\.]{24,}",
]]
# Sensitive files: allowed, but the PR's Security section must name each one.
SENSITIVE = [(re.compile(p, re.I), why) for p, why in [
    (r"^\.claude/|^\.githooks/|^\.github/", "agent or git hooks, skills or CI: code that runs on every tool call or push"),
    (r"^configs/prod_cases\.json$", "the production registry"),
    (r"(^|/)[A-Z_]*BIBLE\.md$|^AGENTS\.md$|^CLAUDE\.md$", "the rules agents follow"),
    (r"^tools/(prod_bible|cicd_gate|preflight|agent_monitor|versions|board)\.py$|^tools/frozen_tests\.json$",
     "the enforcement tooling itself"),
    (r"(^|/)requirements[^/]*\.txt$|(^|/)pyproject\.toml$|(^|/)setup\.(py|cfg)$|(^|/)package(-lock)?\.json$|\.lock$",
     "dependencies (supply chain)"),
    (r"(^|/)Dockerfile[^/]*$|\.sh$|\.ps1$|\.bat$", "a script or image that runs code"),
    (r"\.(exe|dll|so|dylib|bin|whl)$", "a binary"),
    (r"^src/scoring\.py$|^src/.*(verifier|grader)[^/]*\.py$", "a grader or verifier (CLAUDE.md: ask the user first)"),
]]
# Risky added lines: allowed, but the PR's Security section must name the file. In docs (.md, .txt) only the
# last two apply: rules legitimately mention --no-verify or pip install.
DOC_ONLY = 2
RISKY = [(re.compile(p, re.I), why) for p, why in [
    (r"shell\s*=\s*True|\bos\.system\(", "runs a shell command"),
    (r"(?<![.\w])(eval|exec)\(", "eval/exec of a string"),
    (r"pickle\.loads?\(|torch\.load\(|joblib\.load\(", "loads pickled data (can run code)"),
    (r"yaml\.load\((?![^)]*Loader)", "yaml.load without a safe loader"),
    (r"verify\s*=\s*False", "turns off TLS verification"),
    (r"\b(curl|wget|iwr|Invoke-WebRequest)\b.*\|\s*(sh|bash|iex|python)\b", "pipes a download into a shell"),
    (r"--no-verify|core\.hookspath", "skips or redirects git hooks"),
    (r"chmod\s+777|Set-ExecutionPolicy", "loosens permissions"),
    (r"\b(pip|pip3|npm|uv)\s+install\b", "installs a package"),
    (r"b64decode\(|base64\s+(-d|--decode)", "decodes an embedded payload"),
    (r"ignore (all |any )?(previous|prior|above) instructions", "prompt-injection text"),
    (r"://[^/\s:@'\"]+:[^/\s@'\"]{6,}@", "credentials in a URL"),
]]


def git(root, *args, check=True):
    r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def has(root, ref):
    return bool(git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False).strip())


def default_base(root):
    return next((b for b in BASES if has(root, b)), None)


def current_branch(root):
    return git(root, "rev-parse", "--abbrev-ref", "HEAD", check=False).strip()


def changed(root, base, head):
    """[(status, path)] of head's changes since it forked from base."""
    out = []
    for line in git(root, "diff", "--name-status", "--no-renames", f"{base}...{head}").splitlines():
        status, _, path = line.partition("\t")
        out.append((status[:1], path.replace("\\", "/")))
    return out


def added_lines(root, base, head):
    """[(path, line number, text)] of lines head adds since it forked from base."""
    out, path, n = [], None, 0
    for line in git(root, "diff", "-U0", "--no-color", "--no-renames", f"{base}...{head}").splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            n = int(m.group(1)) if m else 0
        elif line.startswith("+") and path:
            out.append((path, n, line[1:]))
            n += 1
    return out


def mask(text):
    for p in SECRETS:
        text = p.sub(lambda m: m.group(0)[:6] + "***", text)
    return text


def scan(root, base, head):
    """{'block': [...], 'ack': {path: [reasons]}, 'warn': [...]} for head's changes since base."""
    block, ack, warn = [], {}, []
    for status, path in changed(root, base, head):
        if status == "D":
            continue
        for p, why in FORBIDDEN:
            if p.search(path):
                block.append(f"{path}: {why} must never be committed")
        for p, why in SENSITIVE:
            if p.search(path):
                ack.setdefault(path, []).append(why)
        size = git(root, "cat-file", "-s", f"{head}:{path}", check=False).strip()
        if size.isdigit() and int(size) > BIG_FILE:
            warn.append(f"{path}: {int(size) // 1_000_000} MB (large files belong outside git)")
    for path, n, text in added_lines(root, base, head):
        for p in SECRETS:
            if p.search(text):
                block.append(f"{path}:{n}: looks like a secret: {mask(text.strip())[:120]}")
        for p, why in (RISKY[-DOC_ONLY:] if path.lower().endswith((".md", ".txt")) else RISKY):
            if p.search(text):
                ack.setdefault(path, []).append(f"line {n}: {why}")
    return {"block": block, "ack": ack, "warn": warn}


def cases_changed(root, base, head):
    """{case id: version} for production cases that are new or changed version on head since base."""
    def reg(ref):
        try:
            return {c["id"]: c.get("version") for c in json.loads(git(root, "show", f"{ref}:configs/prod_cases.json")).get("cases", [])}
        except (RuntimeError, ValueError):
            return {}
    before, after = reg(git(root, "merge-base", base, head).strip()), reg(head)
    return {cid: v for cid, v in after.items() if before.get(cid) != v}


def agy_branches(root):
    refs = git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads/antigravity", "refs/remotes/origin/antigravity")
    return [r for r in refs.split() if r]


def sync(root, base, head):
    """How this branch stands next to Antigravity's work: files both touched, commits it has that we lack."""
    mine = {p for _, p in changed(root, base, head)}
    out = {"behind_base": int(git(root, "rev-list", "--count", f"{head}..{base}").strip() or 0), "branches": [],
           "overlap": [], "alerts": [], "agy_hooks": os.path.isfile(os.path.join(main_root(root), ".agents", "hooks.json"))}
    for b in agy_branches(root):
        theirs = {p for _, p in changed(root, head, b)}        # only what Antigravity changed after forking from us
        both = sorted(mine & theirs)
        out["branches"].append({"name": b, "commits_not_here": int(git(root, "rev-list", "--count", f"{head}..{b}").strip() or 0),
                                "files": len(theirs), "overlap": both})
        out["overlap"] += [p for p in both if p not in out["overlap"]]
    try:
        try:
            from tools import agent_monitor
        except ImportError:
            import agent_monitor
        week = time.time() - 7 * 86400
        for e in agent_monitor.read_events(main_root(root)):
            level, notes = agent_monitor.assess(e)
            if level and datetime.fromisoformat(e["ts"]).timestamp() > week:
                flat = lambda x, n: " ".join(str(x).split())[:n]          # noqa: E731  (commands span lines)
                out["alerts"].append(f"{e['ts'][:16]} {e['agent']} [{level}] {flat(e['target'], 80)}: {flat('; '.join(notes), 120)}")
    except Exception:
        pass
    return out


def main_root(root):
    """The main checkout (where runs/, logs/ and .agents/ live) even from a git worktree."""
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False).strip()
    return os.path.dirname(common) if common else root


def pr_path(branch):
    return f"{PR_DIR}/{branch.replace('/', '__')}.md"


def read_pr(root, head, branch):
    """The PR description as committed on head (what is pushed), or from the working tree when head is None."""
    if head is None:
        try:
            with open(os.path.join(root, pr_path(branch)), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return None
    r = subprocess.run(["git", "-C", root, "show", f"{head}:{pr_path(branch)}"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return r.stdout if r.returncode == 0 else None


def sections(text):
    out, name = {}, None
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            name = m.group(1)
            out[name] = ""
        elif name:
            out[name] += line + "\n"
    return out


def validate_pr(text, found, synced, cases):
    """Problems with a PR description, [] if it is complete."""
    if text is None:
        return ["no PR description: run `python tools/cicd_gate.py pr-template`, fill it in, and commit it"]
    probs = []
    title = next((l for l in text.splitlines() if l.strip()), "")
    if not title.startswith("# ") or not 5 <= len(title[2:].strip()) <= 72:
        probs.append("first line must be `# <title>`, 5-72 characters")
    if re.search(r"\bTODO\b|<fill", text):
        probs.append("still has TODO placeholders")
    sec = sections(text)
    for s in SECTIONS:
        if not sec.get(s, "").strip():
            probs.append(f"section `## {s}` is missing or empty")
    for cid, version in cases.items():
        if cid not in sec.get("Production cases", "") or str(version) not in sec.get("Production cases", ""):
            probs.append(f"`## Production cases` must name {cid} {version}")
    tests = sec.get("Tests", "")
    if not re.search(r"Ran \d+ tests", tests) or not re.search(r"\bOK\b", tests) or "FAILED" in tests:
        probs.append("`## Tests` must paste a passing run (`Ran N tests` ... `OK`), e.g. from prod_bible.py check --run-tests")
    for path in found["ack"]:
        if path not in sec.get("Security", ""):
            probs.append(f"`## Security` must acknowledge {path} ({found['ack'][path][0]})")
    for path in synced["overlap"]:
        if path not in sec.get("Antigravity sync", ""):
            probs.append(f"`## Antigravity sync` must mention {path} (Antigravity changed it too)")
    return probs


def template(branch, base, found, synced, cases, commits):
    ack = "\n".join(f"- `{p}`: {'; '.join(r[:3])}. TODO: why this is safe" for p, r in found["ack"].items()) or "- No sensitive files or risky lines."
    over = "\n".join(f"- `{p}`: TODO: how this branch and Antigravity's change fit together" for p in synced["overlap"])
    agy = "\n".join(f"- `{b['name']}`: {b['commits_not_here']} commits not on this branch" for b in synced["branches"]) or "- No Antigravity branches."
    return f"""# TODO: one-line title

Branch `{branch}` into `{base}`. Generated by `python tools/cicd_gate.py pr-template`; replace every TODO.

## Summary
TODO: what changed and why, in a few lines.

Commits:
{commits.strip() or '(none)'}

## Production cases
{chr(10).join(f'- {c} {v}: TODO: what changed' for c, v in cases.items()) or '- No case versions changed.'}

## Tests
TODO: paste the last lines of `python tools/prod_bible.py check --run-tests` (Ran N tests ... OK).

## Security
{ack}

## Antigravity sync
{agy}
{over or '- No files changed by both.'}

## Not verified
TODO: what was not run or not checked.

## Rollback
TODO: e.g. the user reverts the merge commit (`git revert -m 1 <merge-sha>`).
"""


# ---------------------------------------------------------------- commands

def show(title, items, mark):
    print(f"  {title}: {'none' if not items else ''}")
    for i in items:
        print(f"    {mark} {i}")


def report_scan(found):
    show("blocked", found["block"], "BLOCK")
    print(f"  needs acknowledging in the PR's Security section: {'none' if not found['ack'] else ''}")
    for p, reasons in found["ack"].items():
        print(f"    ACK   {p}: {'; '.join(reasons[:4])}" + (f" (+{len(reasons) - 4} more)" if len(reasons) > 4 else ""))
    for w in found["warn"]:
        print(f"    WARN  {w}")


def report_sync(s):
    print(f"  base moved on: {s['behind_base']} commits on the base are not on this branch" if s["behind_base"]
          else "  up to date with the base")
    for b in s["branches"]:
        print(f"  {b['name']}: {b['commits_not_here']} commits not here, {b['files']} files changed"
              + (f", overlap: {', '.join(b['overlap'])}" if b["overlap"] else ""))
    if not s["branches"]:
        print("  no Antigravity branches")
    print("  Antigravity hooks installed (.agents/hooks.json): " + ("yes" if s["agy_hooks"] else "NO: run prod_bible.py install-agy-hooks"))
    show("agent alerts, last 7 days (agent_monitor)", s["alerts"][-10:], "!")


def resolve(a, root):
    base = a.base or default_base(root)
    if not base:
        raise SystemExit("  no base branch (origin/dev, origin/main, dev or main) found")
    return base, a.head or "HEAD", a.branch or current_branch(root)


def gate(root, base, head, branch, pushed_sha=None):
    """Everything a push of branch needs. Returns (blockers, found, synced, cases)."""
    found, synced = scan(root, base, head), sync(root, base, head)
    cases = cases_changed(root, base, head)
    blockers = list(found["block"])
    blockers += validate_pr(read_pr(root, pushed_sha or head, branch), found, synced, cases)
    hooks = git(root, "config", "core.hooksPath", check=False).strip()
    if hooks != ".githooks":
        blockers.append("git hooks are not installed (git config core.hooksPath .githooks), so pushes skip this gate")
    return blockers, found, synced, cases


def log(root, record):
    path = os.path.join(main_root(root), "logs", "cicd", "gate.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), **record}) + "\n")


def cmd_check(a, root):
    base, head, branch = resolve(a, root)
    print(f"  CI/CD gate: {branch} vs {base}")
    blockers, found, synced, cases = gate(root, base, head, branch)
    report_scan(found)
    report_sync(synced)
    print(f"  production cases changed: {', '.join(f'{c} {v}' for c, v in cases.items()) or 'none'}")
    show("blockers", blockers, "X")
    print("  gate: " + ("BLOCKED" if blockers else "PASS"))
    return 1 if blockers else 0


def cmd_pre_push(a, root):
    """Git pre-push hook: stdin has `<local ref> <local sha> <remote ref> <remote sha>` per pushed ref."""
    base = default_base(root)
    failed = False
    for line in sys.stdin.read().splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[1] == ZERO or not parts[0].startswith("refs/heads/"):
            continue                                       # deletions and tags are not branch pushes
        branch, sha = parts[0][len("refs/heads/"):], parts[1]
        if not base:
            print("  CI/CD gate: no base branch found", file=sys.stderr)
            return 1
        blockers, found, synced, cases = gate(root, base, sha, branch, sha)
        log(root, {"branch": branch, "sha": sha, "base": base, "blockers": blockers})
        if blockers:
            failed = True
            print(f"  CI/CD gate BLOCKED the push of {branch} (CICD_BIBLE.md):", file=sys.stderr)
            for b in blockers:
                print(f"    X {b}", file=sys.stderr)
        else:
            print(f"  CI/CD gate: {branch} passes ({len(found['ack'])} sensitive files acknowledged)")
    waiver = os.environ.get("BROWNOUT_GATE_WAIVER", "").strip()
    if failed and waiver:
        log(root, {"waiver": waiver, "user": git(root, "config", "user.name", check=False).strip()})
        path = os.path.join(main_root(root), "logs", "cicd", "waivers.jsonl")
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "reason": waiver}) + "\n")
        print(f"  CI/CD gate waived by the user: {waiver} (record it in PROD_BIBLE.md Part III)", file=sys.stderr)
        return 0
    return 1 if failed else 0


def cmd_incoming(a, root):
    ref = a.ref
    if not has(root, ref):
        print(f"  no such ref: {ref} (git fetch first)")
        return 1
    commits = git(root, "log", "--oneline", f"HEAD..{ref}").strip()
    print(f"  incoming from {ref}: {len(commits.splitlines()) if commits else 0} commits")
    for c in commits.splitlines()[:20]:
        print(f"    {c}")
    found = scan(root, "HEAD", ref)
    report_scan(found)
    if found["block"]:
        print("  do NOT pull or merge: it brings in secrets or forbidden files")
        return 1
    hooks = [p for p in found["ack"] if p.startswith((".claude/", ".githooks/", ".github/", ".agents/")) or
             p in ("tools/prod_bible.py", "tools/cicd_gate.py")]
    if found["ack"]:
        print("  needs a human review before merging" + (f": {', '.join(hooks)} change code that runs on every tool "
              "call or push" if hooks else "") + ". Read those diffs (git diff HEAD..." + ref + " -- <path>).")
        return 3
    print("  clean: nothing sensitive incoming")
    return 0


def cmd_security(a, root):
    base, head, branch = resolve(a, root)
    print(f"  security scan: {branch} vs {base}")
    found = scan(root, base, head)
    report_scan(found)
    return 1 if found["block"] else 0


def cmd_sync(a, root):
    base, head, branch = resolve(a, root)
    print(f"  sync: {branch} vs {base}, next to Antigravity")
    report_sync(sync(root, base, head))
    return 0


def cmd_pr(a, root):
    base, head, branch = resolve(a, root)
    found, synced, cases = scan(root, base, head), sync(root, base, head), cases_changed(root, base, head)
    probs = validate_pr(read_pr(root, None, branch), found, synced, cases)
    print(f"  PR description {pr_path(branch)}: " + ("ok" if not probs else "INCOMPLETE"))
    for p in probs:
        print(f"    X {p}")
    return 1 if probs else 0


def cmd_pr_template(a, root):
    base, head, branch = resolve(a, root)
    path = os.path.join(root, pr_path(branch))
    if os.path.exists(path) and not a.force:
        print(f"  {pr_path(branch)} exists; edit it, or pass --force to regenerate")
        return 1
    found, synced, cases = scan(root, base, head), sync(root, base, head), cases_changed(root, base, head)
    commits = git(root, "log", "--oneline", "--no-decorate", f"{base}..{head}")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(template(branch, base, found, synced, cases, "\n".join("- " + c for c in commits.splitlines())))
    print(f"  wrote {pr_path(branch)}: fill in every TODO, commit it, then run `python tools/cicd_gate.py check`")
    return 0


def main(argv=None, root=None):
    p = argparse.ArgumentParser(prog="cicd_gate", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("check", "security", "sync", "pr", "pr-template"):
        s = sub.add_parser(name)
        s.add_argument("--base")
        s.add_argument("--head")
        s.add_argument("--branch")
        if name == "pr-template":
            s.add_argument("--force", action="store_true")
    s = sub.add_parser("incoming")
    s.add_argument("ref")
    sub.add_parser("pre-push")
    a = p.parse_args(argv)
    root = root or ROOT
    return {"check": cmd_check, "security": cmd_security, "sync": cmd_sync, "pr": cmd_pr, "pr-template": cmd_pr_template,
            "incoming": cmd_incoming, "pre-push": cmd_pre_push}[a.cmd](a, root)


if __name__ == "__main__":
    sys.exit(main())
