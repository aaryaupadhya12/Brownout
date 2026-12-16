"""Compare this machine against configs/support_matrix.json: what Brownout was last run and verified at.

    python -m tools.support_check            # table: ok / DRIFT / missing / manual, plus the Claude Code flags
    python -m tools.support_check --strict   # exit 2 on any drift (use before a release or a paid run)
    python -m tools.support_check --json out.json

Drift is not an error by itself: it means "this version has not been re-validated". Docs/SUPPORTED_VERSIONS.html
says what to re-run for each component before moving its pin. Offline and standard library only; it runs
`claude --version`, `claude --help` and `git --version`, nothing that costs money.
"""

import argparse
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATRIX = os.path.join(ROOT, "configs", "support_matrix.json")


def _command(cmd):
    exe = shutil.which(cmd[0])
    if not exe:
        return None
    try:
        out = subprocess.run([exe] + cmd[1:], capture_output=True, text=True, timeout=60)
        return (out.stdout or "") + (out.stderr or "")
    except (OSError, subprocess.TimeoutExpired):
        return None


def current(check, root=ROOT, command=_command):
    """What this machine has now for one component, or None if it can't be found."""
    kind = check["kind"]
    if kind == "python":
        return platform.python_version()
    if kind == "package":
        try:
            return importlib.metadata.version(check["package"])
        except importlib.metadata.PackageNotFoundError:
            return None
    if kind == "command":
        out = command(check["cmd"])
        m = out and re.search(check["pattern"], out)
        return m.group(1) if m else None
    if kind == "file":
        p = os.path.join(root, check["path"])
        if not os.path.exists(p):
            return None
        with open(p, encoding="utf-8", errors="replace") as f:
            m = re.search(check["pattern"], f.read())
        return m.group(1) if m else None
    return "manual"


def claude_flags(contract, command=_command):
    """Flags ClaudeCodeAgent passes that `claude --help` no longer lists. None if claude is not installed."""
    out = command(["claude", "--help"])
    if out is None:
        return None
    missing = [f for f in contract["flags"] if f != "-p" and not re.search(re.escape(f) + r"\b", out)]
    if contract.get("permission_mode_value") and contract["permission_mode_value"] not in out:
        missing.append(f"--permission-mode {contract['permission_mode_value']}")
    return missing


def check_all(matrix, root=ROOT, command=_command):
    rows = []
    for c in matrix["components"]:
        now = current(c["check"], root, command)
        status = ("manual" if now == "manual" else "missing" if now is None
                  else "ok" if now == c["operated"] else "DRIFT")
        rows.append({"name": c["name"], "area": c["area"], "operated": c["operated"], "now": now, "status": status})
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--matrix", default=MATRIX)
    ap.add_argument("--strict", action="store_true", help="exit 2 on drift, missing, or a missing Claude Code flag")
    ap.add_argument("--json", help="write the result here")
    a = ap.parse_args(argv)
    with open(a.matrix, encoding="utf-8") as f:
        matrix = json.load(f)
    rows = check_all(matrix)
    flags = claude_flags(matrix["claude_code_contract"])

    print(f"support matrix {matrix['matrix_date']} (Brownout {matrix['brownout_commit'][:10]})")
    for r in rows:
        mark = {"ok": " ok ", "DRIFT": "DRIFT", "missing": "miss", "manual": "manual"}[r["status"]]
        extra = "" if r["status"] in ("ok", "manual") else f"  now {r['now']}"
        print(f"  [{mark:>6}] {r['area']:<10} {r['name']:<24} {r['operated']}{extra}")
    if flags is None:
        print("  [  miss] agent      claude --help             Claude Code is not on PATH")
    elif flags:
        print(f"  [ DRIFT] agent      claude --help             flags ClaudeCodeAgent needs are gone: {flags}")
    else:
        print(f"  [  ok  ] agent      claude --help             all {len(matrix['claude_code_contract']['flags'])} "
              "flags ClaudeCodeAgent passes still exist")
    bad = [r for r in rows if r["status"] in ("DRIFT", "missing")] + ([1] if flags else [])
    print(f"  {sum(r['status'] == 'ok' for r in rows)} ok, {len(bad)} to re-validate"
          + (" (see Docs/SUPPORTED_VERSIONS.html)" if bad else ""))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"rows": rows, "claude_missing_flags": flags}, f, indent=1)
    return 2 if a.strict and bad else 0


if __name__ == "__main__":
    sys.exit(main())
