"""Audit git-tracked files and site/ for leaked API keys, tokens, and accidental local-path exposure.

Usage:
    python research/audit_exposure.py

Read-only: prints counts and file:line hits (never prints secret values).
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SECRET_PATTERNS = [
    ("OpenAI/Anthropic/Generic key", re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}")),
    ("GitHub PAT", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("HuggingFace token", re.compile(r"\bhf_[A-Za-z0-9]{20,}")),
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}")),
    ("Daytona/Bearer token", re.compile(r"(?i)\b(?:dtn_[A-Za-z0-9_-]{16,}|bearer\s+[A-Za-z0-9._~+/=-]{20,})")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("Private key header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("Hardcoded secret literal", re.compile(
        r"(?i)(?:api_key|secret_key|hf_token|daytona_api_key|wandb_api_key|anthropic_api_key|openai_api_key)"
        r"\s*[:=]\s*['\"](?!\*{3}|YOUR_|<|test|fake|dummy|placeholder)[A-Za-z0-9._-]{12,}['\"]"
    )),
]

LOCAL_EXPOSURE_PATTERNS = [
    ("Local Windows user path", re.compile(r"C:[\\/]Users[\\/][A-Za-z0-9_.-]+", re.I)),
    ("Local D: drive path", re.compile(r"\bD:[\\/][A-Za-z0-9_.-]+")),
]


def scan_files(paths, patterns):
    hits = []
    for rel in paths:
        full = os.path.join(ROOT, rel)
        if not os.path.isfile(full) or rel.endswith((".png", ".jpg", ".jpeg", ".ico", ".pyc", ".pdf", ".zip")):
            continue
        with open(full, "r", encoding="utf-8", errors="ignore") as f:
            for lineno, line in enumerate(f, 1):
                for label, pat in patterns:
                    if pat.search(line):
                        hits.append((rel, lineno, label))
    return hits


def main():
    tracked = subprocess.check_output(["git", "-C", ROOT, "ls-files"], text=True).splitlines()
    secret_hits = scan_files(tracked, SECRET_PATTERNS)

    # Also check site/ specifically for local paths before Cloudflare deploy
    site_files = [f for f in tracked if f.startswith("site/")]
    site_local_hits = scan_files(site_files, LOCAL_EXPOSURE_PATTERNS)

    # Check git-ignored sensitive files
    sensitive = [".env", "runs", "logs/agents/events.jsonl", ".agents/hooks.json"]
    tracked_sensitive = [p for p in sensitive if any(t == p or t.startswith(p + "/") for t in tracked)]

    print(f"Tracked files scanned: {len(tracked)}")
    print(f"API key / secret hits: {len(secret_hits)}")
    for rel, ln, label in secret_hits:
        print(f"  [SECRET] {rel}:{ln} ({label})")

    print(f"Tracked sensitive paths (.env/runs/logs/.agents): {len(tracked_sensitive)}")
    for p in tracked_sensitive:
        print(f"  [SENSITIVE TRACKED] {p}")

    print(f"Local machine path mentions inside public site/ ({len(site_files)} files): {len(site_local_hits)}")
    for rel, ln, label in site_local_hits:
        print(f"  [SITE LOCAL PATH] {rel}:{ln} ({label})")

    return 1 if (secret_hits or tracked_sensitive) else 0


if __name__ == "__main__":
    sys.exit(main())
