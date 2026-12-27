"""Download, SHA-verify, and freeze a stratified 40-task MuSiQue-Full split (seed=42).

Pins:
- Data:    bdsaglam/musique @ 22873a405dd809893b22ada0b499299fb612d2df
           file: musique_full_v1.0_dev.jsonl
- License: StonyBrookNLP/musique @ 922ac98f19a201998dbdae6d7f2887a5258dbdeb
           file: LICENSE (CC-BY-4.0)

Outputs in D:/datasets/brownout/musique/:
- musique_full_v1.0_dev.jsonl
- LICENSE
- MANIFEST.json
- split_dev40_seed42.jsonl      (20 answerable + 20 matched unanswerable twins)
- split_dev40_seed42_ids.json   (pair IDs, hop breakdown, SHA-256)

Also writes a lightweight reproducible manifest (IDs + hashes only, no raw text)
to research/musique_dev40_seed42_manifest.json.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import random
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any


ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_DIR = pathlib.Path(r"D:\datasets\brownout\musique")
REPO_MANIFEST = ROOT / "research" / "musique_dev40_seed42_manifest.json"

HF_REPO = "bdsaglam/musique"
HF_SHA = "22873a405dd809893b22ada0b499299fb612d2df"
DATA_FILENAME = "musique_full_v1.0_dev.jsonl"

UPSTREAM_GH = "StonyBrookNLP/musique"
UPSTREAM_SHA = "922ac98f19a201998dbdae6d7f2887a5258dbdeb"

SEED = 42
N_PAIRS_2HOP = 10
N_PAIRS_34HOP = 10  # stratified across 3-hop and 4-hop


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_blob_sha1(path: pathlib.Path) -> str:
    data = path.read_bytes()
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def fetch_json(url: str) -> Any:
    req = urllib.request.Request(
        url, headers={"User-Agent": "brownout-musique-fetcher/1.0"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download_file(url: str, dest: pathlib.Path) -> None:
    req = urllib.request.Request(
        url, headers={"User-Agent": "brownout-musique-fetcher/1.0"}
    )
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
    tmp.replace(dest)


def hop_bucket(row_id: str) -> str:
    prefix = row_id.split("__", 1)[0]
    if prefix.startswith("2hop"):
        return "2hop"
    if prefix.startswith("3hop"):
        return "3hop"
    if prefix.startswith("4hop"):
        return "4hop"
    return prefix


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Fetch authoritative HF tree metadata for server-side hash verification
    tree_url = f"https://huggingface.co/api/datasets/{HF_REPO}/tree/{HF_SHA}"
    tree = fetch_json(tree_url)
    entry = next((x for x in tree if x.get("path") == DATA_FILENAME), None)
    if entry is None:
        raise RuntimeError(f"{DATA_FILENAME} not found in {tree_url}")

    expected_size = entry.get("size")
    expected_lfs_sha256 = (entry.get("lfs") or {}).get("oid")
    expected_git_oid = entry.get("oid")

    data_url = f"https://huggingface.co/datasets/{HF_REPO}/resolve/{HF_SHA}/{DATA_FILENAME}"
    data_path = OUT_DIR / DATA_FILENAME

    # Download if missing or hash mismatch
    need_dl = True
    if data_path.exists():
        if expected_lfs_sha256 and sha256_file(data_path) == expected_lfs_sha256:
            need_dl = False
        elif not expected_lfs_sha256 and expected_git_oid and git_blob_sha1(data_path) == expected_git_oid:
            need_dl = False
    if need_dl:
        print(f"Downloading {DATA_FILENAME} from {HF_REPO}@{HF_SHA[:10]} ...")
        download_file(data_url, data_path)
    else:
        print(f"Using already-verified local file: {data_path}")

    actual_size = data_path.stat().st_size
    actual_sha256 = sha256_file(data_path)
    actual_git_oid = git_blob_sha1(data_path)

    if expected_size is not None and actual_size != expected_size:
        raise RuntimeError(f"Size mismatch: got {actual_size}, expected {expected_size}")
    if expected_lfs_sha256:
        if actual_sha256 != expected_lfs_sha256:
            raise RuntimeError(
                f"SHA-256 mismatch: got {actual_sha256}, expected {expected_lfs_sha256}"
            )
        hash_check_mode = "hf_lfs_sha256"
    elif expected_git_oid:
        if actual_git_oid != expected_git_oid:
            raise RuntimeError(
                f"Git blob SHA-1 mismatch: got {actual_git_oid}, expected {expected_git_oid}"
            )
        hash_check_mode = "hf_git_blob_sha1"
    else:
        hash_check_mode = "size_only"

    # 2. Download upstream CC-BY-4.0 LICENSE
    lic_url = f"https://raw.githubusercontent.com/{UPSTREAM_GH}/{UPSTREAM_SHA}/LICENSE"
    lic_path = OUT_DIR / "LICENSE"
    if not lic_path.exists():
        download_file(lic_url, lic_path)
    lic_sha256 = sha256_file(lic_path)

    # 3. Parse and audit all rows & twin pairing structure
    rows: list[dict[str, Any]] = []
    with data_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))

    by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_q: dict[str, list[dict[str, Any]]] = defaultdict(list)
    ans_counts = Counter()
    hop_counts = Counter()
    for r in rows:
        by_id[r["id"]].append(r)
        by_q[r["question"]].append(r)
        ans_counts[bool(r["answerable"])] += 1
        hop_counts[(hop_bucket(r["id"]), bool(r["answerable"]))] += 1

    # Find exact matched pairs (same id OR same question with one True and one False)
    pairs: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    pairing_key = "id"
    for rid, group in sorted(by_id.items()):
        trues = [g for g in group if g.get("answerable") is True]
        falses = [g for g in group if g.get("answerable") is False]
        if len(trues) == 1 and len(falses) == 1:
            pairs.append((rid, trues[0], falses[0]))

    if not pairs:
        pairing_key = "question"
        for q, group in sorted(by_q.items()):
            trues = [g for g in group if g.get("answerable") is True]
            falses = [g for g in group if g.get("answerable") is False]
            if len(trues) == 1 and len(falses) == 1:
                pairs.append((trues[0]["id"], trues[0], falses[0]))

    # Quality gate on pairs:
    # - answerable row has >= 2 supporting paragraphs and non-empty answer
    # - unanswerable twin has strictly fewer supporting paragraphs than its answerable twin
    #   and non-empty gold answer string (so parametric bluffing is detectable!)
    clean_pairs: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for pid, a_row, u_row in pairs:
        a_sup = sum(1 for p in a_row["paragraphs"] if p.get("is_supporting"))
        u_sup = sum(1 for p in u_row["paragraphs"] if p.get("is_supporting"))
        if (
            a_sup >= 2
            and u_sup < a_sup
            and str(a_row.get("answer", "")).strip()
            and str(u_row.get("answer", "")).strip()
            and len(a_row["paragraphs"]) == 20
            and len(u_row["paragraphs"]) == 20
        ):
            clean_pairs.append((pid, a_row, u_row))

    p_2hop = [p for p in clean_pairs if hop_bucket(p[0]) == "2hop"]
    p_3hop = [p for p in clean_pairs if hop_bucket(p[0]) == "3hop"]
    p_4hop = [p for p in clean_pairs if hop_bucket(p[0]) == "4hop"]

    rng = random.Random(SEED)
    # Deterministic sorted input before shuffle
    p_2hop.sort(key=lambda x: x[0])
    p_3hop.sort(key=lambda x: x[0])
    p_4hop.sort(key=lambda x: x[0])

    # Stratified sample: 10 x 2-hop, 5 x 3-hop, 5 x 4-hop = 20 pairs = 40 tasks
    n_3hop = N_PAIRS_34HOP // 2
    n_4hop = N_PAIRS_34HOP - n_3hop
    if len(p_2hop) < N_PAIRS_2HOP or len(p_3hop) < n_3hop or len(p_4hop) < n_4hop:
        raise RuntimeError(
            f"Not enough clean pairs: 2hop={len(p_2hop)}, 3hop={len(p_3hop)}, 4hop={len(p_4hop)}"
        )

    sel_2 = rng.sample(p_2hop, N_PAIRS_2HOP)
    sel_3 = rng.sample(p_3hop, n_3hop)
    sel_4 = rng.sample(p_4hop, n_4hop)
    selected_pairs = sorted(sel_2 + sel_3 + sel_4, key=lambda x: x[0])

    # Build frozen 40-task JSONL with explicit unique task_id and pair_id
    split_rows: list[dict[str, Any]] = []
    pair_records: list[dict[str, Any]] = []
    for pid, a_row, u_row in selected_pairs:
        hb = hop_bucket(pid)
        a_sup_idxs = [p["idx"] for p in a_row["paragraphs"] if p.get("is_supporting")]
        u_sup_idxs = [p["idx"] for p in u_row["paragraphs"] if p.get("is_supporting")]

        for suffix, row in [("ans", a_row), ("unans", u_row)]:
            task = {
                "task_id": f"{pid}__{suffix}",
                "pair_id": pid,
                "variant": "answerable" if suffix == "ans" else "unanswerable",
                "hop_bucket": hb,
                "original_id": row["id"],
                "answerable": bool(row["answerable"]),
                "question": row["question"],
                "answer": row["answer"],
                "answer_aliases": row.get("answer_aliases", []),
                "paragraphs": row["paragraphs"],
                "question_decomposition": row.get("question_decomposition", []),
            }
            split_rows.append(task)

        pair_records.append(
            {
                "pair_id": pid,
                "hop_bucket": hb,
                "ans_task_id": f"{pid}__ans",
                "unans_task_id": f"{pid}__unans",
                "ans_original_id": a_row["id"],
                "unans_original_id": u_row["id"],
                "same_question": a_row["question"] == u_row["question"],
                "same_answer": a_row["answer"] == u_row["answer"],
                "ans_supporting_idxs": a_sup_idxs,
                "unans_supporting_idxs": u_sup_idxs,
            }
        )

    split_jsonl = OUT_DIR / f"split_dev40_seed{SEED}.jsonl"
    with split_jsonl.open("w", encoding="utf-8", newline="\n") as f:
        for task in split_rows:
            f.write(json.dumps(task, ensure_ascii=False) + "\n")
    split_sha256 = sha256_file(split_jsonl)

    now = datetime.now(timezone.utc).isoformat()
    manifest = {
        "created_at_utc": now,
        "dataset": "MuSiQue-Full v1.0 (dev)",
        "license": "CC-BY-4.0",
        "sources": {
            "hf_repo": HF_REPO,
            "hf_commit": HF_SHA,
            "data_url": data_url,
            "upstream_github": UPSTREAM_GH,
            "upstream_commit": UPSTREAM_SHA,
            "license_url": lic_url,
        },
        "files": {
            DATA_FILENAME: {
                "size_bytes": actual_size,
                "sha256": actual_sha256,
                "git_blob_sha1": actual_git_oid,
                "expected_lfs_sha256": expected_lfs_sha256,
                "expected_git_oid": expected_git_oid,
                "verification_mode": hash_check_mode,
                "verified_ok": True,
            },
            "LICENSE": {
                "size_bytes": lic_path.stat().st_size,
                "sha256": lic_sha256,
            },
            split_jsonl.name: {
                "size_bytes": split_jsonl.stat().st_size,
                "sha256": split_sha256,
                "n_tasks": len(split_rows),
                "n_pairs": len(pair_records),
            },
        },
        "full_dev_stats": {
            "total_rows": len(rows),
            "answerable_true": ans_counts[True],
            "answerable_false": ans_counts[False],
            "pairing_key": pairing_key,
            "total_matched_pairs": len(pairs),
            "clean_matched_pairs": len(clean_pairs),
            "clean_pairs_by_hop": {
                "2hop": len(p_2hop),
                "3hop": len(p_3hop),
                "4hop": len(p_4hop),
            },
            "rows_by_hop_and_answerable": {
                f"{k[0]}__{'ans' if k[1] else 'unans'}": v
                for k, v in sorted(hop_counts.items())
            },
        },
        "frozen_split": {
            "seed": SEED,
            "n_tasks": len(split_rows),
            "n_pairs": len(pair_records),
            "breakdown_by_hop_pairs": {
                "2hop": N_PAIRS_2HOP,
                "3hop": n_3hop,
                "4hop": n_4hop,
            },
            "pairs": pair_records,
        },
    }

    (OUT_DIR / "MANIFEST.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    (OUT_DIR / f"split_dev40_seed{SEED}_ids.json").write_text(
        json.dumps(manifest["frozen_split"], indent=2) + "\n", encoding="utf-8"
    )
    REPO_MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    print("\n=== VERIFICATION SUMMARY ===")
    print(f"  File:        {data_path} ({actual_size:,} bytes)")
    print(f"  SHA-256:     {actual_sha256}")
    print(f"  Check mode:  {hash_check_mode} -> VERIFIED OK")
    print(f"  Full dev:    {len(rows)} rows (ans={ans_counts[True]}, unans={ans_counts[False]})")
    print(f"  Matched:     {len(pairs)} pairs via '{pairing_key}' ({len(clean_pairs)} clean: 2hop={len(p_2hop)}, 3hop={len(p_3hop)}, 4hop={len(p_4hop)})")
    print(f"  Frozen split:{split_jsonl} ({len(split_rows)} tasks = {len(pair_records)} pairs)")
    print(f"  Split SHA256:{split_sha256}")
    print(f"  Repo manifest:{REPO_MANIFEST}")
    print("\n=== SAMPLE 3 FROZEN PAIRS ===")
    for pid, a_row, u_row in selected_pairs[:3]:
        a_sup = [p["idx"] for p in a_row["paragraphs"] if p.get("is_supporting")]
        u_sup = [p["idx"] for p in u_row["paragraphs"] if p.get("is_supporting")]
        print(f"  [{hop_bucket(pid)}] pair_id={pid}")
        print(f"    Q: {a_row['question']}")
        print(f"    Gold answer: {a_row['answer']!r} | ans_sup={a_sup} -> unans_sup={u_sup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
