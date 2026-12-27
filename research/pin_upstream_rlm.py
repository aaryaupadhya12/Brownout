"""Read-only inspector for pinning upstream Prime Intellect RLM repos, MuSiQue, and Qwen3.5 models.

Strictly read-only HTTPS GET against public GitHub and Hugging Face APIs.
Does not install, execute, or modify any third-party code.
"""

from __future__ import annotations

import json
import pathlib
import urllib.request
from typing import Any


ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_JSON = ROOT / "research" / "upstream_rlm_pins.json"


def fetch_json(url: str) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "brownout-research-pin-inspector/1.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_text(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "brownout-research-pin-inspector/1.0"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", errors="replace")


def inspect_github_repo(owner_repo: str) -> dict[str, Any]:
    meta = fetch_json(f"https://api.github.com/repos/{owner_repo}")
    branch = meta["default_branch"]
    commit = fetch_json(f"https://api.github.com/repos/{owner_repo}/commits/{branch}")
    sha = commit["sha"]
    tree = fetch_json(
        f"https://api.github.com/repos/{owner_repo}/git/trees/{sha}?recursive=1"
    )
    paths = [
        item["path"]
        for item in tree.get("tree", [])
        if item.get("type") == "blob"
    ]
    key_paths = [
        p
        for p in paths
        if any(
            w in p.lower()
            for w in ("rlm", "mcp", "provenance", "ipython", "pyproject", "readme", "license", "harness")
        )
    ]
    return {
        "repo": owner_repo,
        "default_branch": branch,
        "sha": sha,
        "commit_date": commit["commit"]["committer"]["date"],
        "commit_message": commit["commit"]["message"].splitlines()[0],
        "license": (meta.get("license") or {}).get("spdx_id"),
        "description": meta.get("description"),
        "file_count": len(paths),
        "key_paths": key_paths[:80],
    }


def inspect_hf_item(kind: str, repo_id: str) -> dict[str, Any]:
    prefix = "datasets/" if kind == "dataset" else "models/"
    meta = fetch_json(f"https://huggingface.co/api/{prefix}{repo_id}")
    card = meta.get("cardData") or {}
    siblings = [s.get("rfilename") for s in meta.get("siblings", [])]
    return {
        "kind": kind,
        "id": meta.get("id"),
        "sha": meta.get("sha"),
        "lastModified": meta.get("lastModified"),
        "license": card.get("license"),
        "tags": meta.get("tags", [])[:12],
        "file_count": len(siblings),
        "sample_files": siblings[:25],
    }


def main() -> int:
    out: dict[str, Any] = {"github": {}, "huggingface": {}, "raw_excerpts": {}, "errors": []}

    for repo in [
        "PrimeIntellect-ai/nano-rlm",
        "PrimeIntellect-ai/verifiers",
        "PrimeIntellect-ai/prime-rl",
        "StonyBrookNLP/musique",
    ]:
        try:
            out["github"][repo] = inspect_github_repo(repo)
        except Exception as exc:
            out["errors"].append(f"github:{repo}: {exc}")

    for kind, repo_id in [
        ("model", "Qwen/Qwen3.5-9B"),
        ("model", "Qwen/Qwen3.5-9B-Base"),
        ("model", "huihui-ai/Huihui-Qwen3.5-9B-abliterated"),
        ("model", "Qwen/Qwen3.5-4B"),
        ("dataset", "bdsaglam/musique"),
        ("dataset", "dgslibisey/MuSiQue"),
    ]:
        try:
            out["huggingface"][f"{kind}:{repo_id}"] = inspect_hf_item(kind, repo_id)
        except Exception as exc:
            out["errors"].append(f"hf:{kind}:{repo_id}: {exc}")

    # Read-only fetch of key upstream files at exact pinned SHAs
    files_to_read = [
        ("PrimeIntellect-ai/nano-rlm", "README.md"),
        ("PrimeIntellect-ai/nano-rlm", "pyproject.toml"),
        ("PrimeIntellect-ai/nano-rlm", "docs/architecture.md"),
        ("PrimeIntellect-ai/nano-rlm", "docs/runtime-contract.md"),
        ("PrimeIntellect-ai/nano-rlm", "docs/tools.md"),
        ("PrimeIntellect-ai/nano-rlm", "src/rlm/mcp.py"),
        ("PrimeIntellect-ai/nano-rlm", "src/rlm/provenance.py"),
        ("PrimeIntellect-ai/nano-rlm", "src/rlm/tools/ipython.py"),
        ("PrimeIntellect-ai/verifiers", "pyproject.toml"),
        ("PrimeIntellect-ai/prime-rl", "pyproject.toml"),
    ]
    for repo, rel in files_to_read:
        info = out["github"].get(repo)
        if not info:
            continue
        sha = info["sha"]
        url = f"https://raw.githubusercontent.com/{repo}/{sha}/{rel}"
        try:
            text = fetch_text(url)
            out["raw_excerpts"][f"{repo}@{sha[:10]}:{rel}"] = {
                "url": url,
                "chars": len(text),
                "lines": text.count("\n") + 1,
                "head": text[:8000],
            }
        except Exception as exc:
            out["errors"].append(f"raw:{repo}:{rel}: {exc}")

    OUT_JSON.write_text(json.dumps(out, indent=2), encoding="utf-8")

    # Compact stdout summary
    print("=== GITHUB PINS ===")
    for repo, v in out["github"].items():
        print(f"  {repo}: {v['sha']} ({v['commit_date']}, license={v['license']}, files={v['file_count']})")
        print(f"    key_paths: {v['key_paths'][:15]}")
    print("\n=== HUGGING FACE PINS ===")
    for k, v in out["huggingface"].items():
        print(f"  {k}: sha={v['sha']} license={v['license']} files={v['file_count']}")
    print("\n=== RAW EXCERPTS FETCHED ===")
    for k, v in out["raw_excerpts"].items():
        print(f"  {k}: {v['lines']} lines, {v['chars']} chars")
    if out["errors"]:
        print("\n=== ERRORS ===")
        for e in out["errors"]:
            print(" ", e)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
