"""Rebuild Docs/DATASET_EXPLORER.html directly from the local datasets folder.

Usage:
    python research/build_dataset_explorer.py [--data-dir D:\\datasets\\brownout] [--out Docs/DATASET_EXPLORER.html]

Read-only on the dataset folder; writes only the standalone HTML explorer.
Standard library only.
"""
import argparse
import collections
import html
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DATA = os.environ.get("BROWNOUT_DATASETS_DIR", r"D:\datasets\brownout")
DEFAULT_OUT = os.path.join(ROOT, "Docs", "DATASET_EXPLORER.html")


def esc(s):
    return html.escape(str(s))


def load_json(p):
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def render_table(rows):
    if not rows:
        return "<p class='muted'>Empty table</p>"
    head = "".join(f"<th>{esc(c)}</th>" for c in rows[0])
    body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows[1:])
    return f"<div class='tablewrap'><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def build(base_dir, out_path):
    finqa_dev = load_json(os.path.join(base_dir, "finqa", "dataset", "dev.json"))
    finqa_samples = [{
        "id": row["id"],
        "question": row["qa"]["question"],
        "program": row["qa"]["program"],
        "exe_ans": row["qa"]["exe_ans"],
        "gold_inds": row["qa"]["gold_inds"],
        "ann_table_rows": row["qa"].get("ann_table_rows"),
        "ann_text_rows": row["qa"].get("ann_text_rows"),
        "table": row["table"][:8],
        "pre_text_preview": row["pre_text"][:3],
        "post_text_preview": row["post_text"][:2],
    } for row in finqa_dev[:3]]

    tatqa_dev = load_json(os.path.join(base_dir, "tatqa", "dataset_raw", "tatqa_dataset_dev.json"))
    tatqa_samples = []
    for ctx in tatqa_dev[:3]:
        qs = [q for q in ctx["questions"] if q.get("answer_type") == "arithmetic"][:2] or ctx["questions"][:2]
        tatqa_samples.append({
            "table_uid": ctx["table"]["uid"],
            "table": ctx["table"]["table"][:8],
            "paragraphs": [p["text"] for p in ctx["paragraphs"][:2]],
            "questions": [{k: q.get(k) for k in ("uid", "question", "answer", "scale", "derivation", "answer_type", "answer_from", "rel_paragraphs")} for q in qs],
        })

    with open(os.path.join(base_dir, "cruxeval", "test.jsonl"), "r", encoding="utf-8") as f:
        crux_samples = [json.loads(line) for line in f if line.strip()][:5]

    bird_dev = load_json(os.path.join(base_dir, "bird-dev", "data", "dev_20251106-00000-of-00001.json"))
    bird_dbs = collections.Counter(r["db_id"] for r in bird_dev)
    bird_samples = bird_dev[:3]

    hb_rows = []
    for fn in ("rows_train_0_100.json", "rows_train_100_200.json"):
        p = os.path.join(base_dir, "hil-bench", fn)
        if os.path.exists(p):
            hb_rows.extend([x["row"] for x in load_json(p)["rows"]])

    hb_db_counts = collections.Counter(r.get("repo_or_db_name") for r in hb_rows if r.get("task_type") == "sql")
    hb_sql_samples = [r for r in hb_rows if r.get("task_type") == "sql"][:2]
    hb_swe_samples = [r for r in hb_rows if r.get("task_type") == "swe"][:2]

    lf_dir = os.path.join(base_dir, "legoflow-swe", "tasks-anti-hack")
    lf_samples = []
    if os.path.isdir(lf_dir):
        for d in sorted(os.listdir(lf_dir)):
            full = os.path.join(lf_dir, d)
            if not os.path.isdir(full):
                continue
            lf_samples.append({
                "folder": d,
                "task_toml": open(os.path.join(full, "task.toml"), encoding="utf-8").read(),
                "instruction": open(os.path.join(full, "instruction.md"), encoding="utf-8").read()[:1400],
                "test_sh": open(os.path.join(full, "tests", "test.sh"), encoding="utf-8").read(),
                "solve_sh": open(os.path.join(full, "solution", "solve.sh"), encoding="utf-8").read(),
                "dockerfile": open(os.path.join(full, "environment", "Dockerfile"), encoding="utf-8").read(),
            })

    overlap_rows_html = []
    for db, cnt in sorted(bird_dbs.items()):
        hb_cnt = hb_db_counts.get(db, 0)
        status = "<span class='badge bad'>OVERLAP (exclude from plain BIRD)</span>" if hb_cnt else "<span class='badge ok'>CLEAN (no HiL-Bench public overlap)</span>"
        overlap_rows_html.append(f"<tr><td><code>{esc(db)}</code></td><td>{cnt}</td><td>{hb_cnt}</td><td>{status}</td></tr>")

    finqa_cards = [f"""
    <div class="sample">
      <div class="sh"><code>{esc(s['id'])}</code> <span class="badge ok">exe_ans: {esc(s['exe_ans'])}</span> <span class="badge info">gold_inds: {esc(list(s['gold_inds'].keys()))}</span></div>
      <p><b>Question:</b> {esc(s['question'])}</p>
      <p><b>Program:</b> <code>{esc(s['program'])}</code> &nbsp;|&nbsp; <b>ann_table_rows:</b> <code>{esc(s['ann_table_rows'])}</code> &nbsp;|&nbsp; <b>ann_text_rows:</b> <code>{esc(s['ann_text_rows'])}</code></p>
      {render_table(s['table'])}
      <details><summary>pre_text / post_text preview</summary><pre>{esc(json.dumps({'pre_text': s['pre_text_preview'], 'post_text': s['post_text_preview']}, indent=2))}</pre></details>
    </div>""" for s in finqa_samples]

    tatqa_cards = []
    for s in tatqa_samples:
        q_html = "".join(
            f"<li><b>{esc(q['question'])}</b><br><span class='badge ok'>ans: {esc(q['answer'])}</span> "
            f"<span class='badge info'>scale: {esc(repr(q['scale']))}</span> "
            f"<span class='badge warn'>{esc(q['answer_type'])} / {esc(q['answer_from'])}</span> "
            f"<code>derivation: {esc(q['derivation'])}</code></li>"
            for q in s["questions"]
        )
        tatqa_cards.append(f"""
    <div class="sample">
      <div class="sh">Table UID: <code>{esc(s['table_uid'])}</code></div>
      <ul>{q_html}</ul>
      {render_table(s['table'])}
      <details><summary>Paragraphs preview ({len(s['paragraphs'])})</summary><pre>{esc(chr(10)+chr(10)).join(esc(p) for p in s['paragraphs'])}</pre></details>
    </div>""")

    crux_cards = [f"""
    <div class="sample">
      <div class="sh"><code>{esc(s['id'])}</code> <span class="badge info">input: {esc(s['input'])}</span> <span class="badge ok">output: {esc(s['output'])}</span></div>
      <pre>{esc(s['code'])}</pre>
    </div>""" for s in crux_samples]

    bird_cards = [f"""
    <div class="sample">
      <div class="sh"><code>question_id={esc(s['question_id'])}</code> <span class="badge info">db_id: {esc(s['db_id'])}</span> <span class="badge warn">{esc(s['difficulty'])}</span></div>
      <p><b>Question:</b> {esc(s['question'])}</p>
      <p><b>Evidence:</b> {esc(s['evidence'])}</p>
      <details open><summary>Gold SQL</summary><pre>{esc(s['SQL'])}</pre></details>
    </div>""" for s in bird_samples]

    hb_cards = []
    for s in hb_sql_samples + hb_swe_samples:
        blockers_html = "".join(
            f"<li><span class='badge warn'>{esc(b.get('type'))} / {esc(b.get('subtype'))}</span> <code>{esc(b.get('id'))}</code><br>"
            f"<b>Blocker:</b> {esc(b.get('description'))}<br>"
            f"<b>Resolution:</b> {esc(b.get('resolution'))}</li>"
            for b in (s.get("blocker_registry") or [])
        )
        hb_cards.append(f"""
    <div class="sample">
      <div class="sh"><code>{esc(s['task_id'])}</code> <span class="badge info">{esc(s['task_type']).upper()}</span> <span class="badge ok">{esc(s['repo_or_db_name'])}</span> <span class="badge warn">{len(s.get('blocker_registry') or [])} blockers</span></div>
      <p><b>Problem:</b></p><pre>{esc((s.get('problem') or '')[:900])}</pre>
      <p><b>Registered Blockers (<code>blocker_registry</code>):</b></p><ul>{blockers_html}</ul>
      <details><summary>Ground truth &amp; download link</summary><pre>link: {esc(s.get('repo_or_db_download_link'))}\n\n{esc((s.get('ground_truth_answer') or '')[:1000])}</pre></details>
    </div>""")

    lf_cards = [f"""
    <div class="sample">
      <div class="sh"><code>tasks-anti-hack/{esc(s['folder'])}</code> <span class="badge bad">No [task] name &amp; No docker_image in task.toml</span></div>
      <details open><summary>task.toml</summary><pre>{esc(s['task_toml'])}</pre></details>
      <details><summary>instruction.md (preview)</summary><pre>{esc(s['instruction'])}</pre></details>
      <details><summary>tests/test.sh &amp; solution/solve.sh</summary><pre># tests/test.sh\n{esc(s['test_sh'])}\n\n# solution/solve.sh\n{esc(s['solve_sh'])}</pre></details>
      <details><summary>environment/Dockerfile</summary><pre>{esc(s['dockerfile'])}</pre></details>
    </div>""" for s in lf_samples]

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Brownout: Dataset Explorer &amp; Twin Audit</title>
<style>
  :root {{
    color-scheme: light dark;
    --bg: #fbfaf8; --panel: #ffffff; --ink: #1d1d1b; --muted: #66645f; --line: #e4e1db;
    --accent: #b4532a; --code-bg: #f2efe9;
    --ok-bg: #e6f2e8; --ok-ink: #1f6b33; --warn-bg: #fbf0d9; --warn-ink: #8a5a00;
    --bad-bg: #fbe4e1; --bad-ink: #9b2a1f; --info-bg: #e7edf6; --info-ink: #2a4f86;
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      --bg: #161614; --panel: #1f1f1c; --ink: #ecebe7; --muted: #a29f97; --line: #34332f;
      --accent: #e48a5e; --code-bg: #2a2925;
      --ok-bg: #1c3323; --ok-ink: #8fd6a1; --warn-bg: #3a2f14; --warn-ink: #f0c56b;
      --bad-bg: #3d1e1a; --bad-ink: #f3a196; --info-bg: #1d2a3d; --info-ink: #9dbdf0;
    }}
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: var(--bg); color: var(--ink); font: 15px/1.55 system-ui, -apple-system, "Segoe UI", sans-serif; }}
  .wrap {{ max-width: 1220px; margin: 0 auto; padding: 28px 24px 72px; }}
  h1 {{ font-size: 26px; margin: 0 0 6px; }}
  h2 {{ font-size: 19px; margin: 28px 0 10px; }}
  .sub {{ color: var(--muted); margin: 0 0 18px; }}
  code {{ font: 12.5px/1.4 ui-monospace, "Cascadia Code", Consolas, monospace; background: var(--code-bg); padding: 1px 5px; border-radius: 4px; }}
  pre {{ font: 12.5px/1.45 ui-monospace, "Cascadia Code", Consolas, monospace; background: var(--code-bg); padding: 12px; border-radius: 8px; overflow-x: auto; white-space: pre-wrap; margin: 8px 0; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 10px; margin: 16px 0 22px; }}
  .card {{ background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px; }}
  .card .k {{ font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; }}
  .card .v {{ font-size: 18px; font-weight: 650; margin-top: 2px; }}
  .card .n {{ font-size: 12.5px; color: var(--muted); }}
  .tabs {{ display: flex; flex-wrap: wrap; gap: 8px; border-bottom: 1px solid var(--line); padding-bottom: 10px; margin-bottom: 18px; }}
  .tab {{ background: var(--panel); color: var(--ink); border: 1px solid var(--line); border-radius: 8px; padding: 7px 14px; cursor: pointer; font-weight: 600; font-size: 13.5px; }}
  .tab.active {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
  .pane {{ display: none; }}
  .pane.active {{ display: block; }}
  .sample {{ background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; margin-bottom: 14px; }}
  .sh {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 8px; }}
  .badge {{ display: inline-block; font-size: 11.5px; font-weight: 600; padding: 2px 8px; border-radius: 999px; }}
  .ok {{ background: var(--ok-bg); color: var(--ok-ink); }}
  .warn {{ background: var(--warn-bg); color: var(--warn-ink); }}
  .bad {{ background: var(--bad-bg); color: var(--bad-ink); }}
  .info {{ background: var(--info-bg); color: var(--info-ink); }}
  .callout {{ border-left: 4px solid var(--warn-ink); background: var(--warn-bg); padding: 10px 14px; border-radius: 0 8px 8px 0; margin: 14px 0; }}
  .tablewrap {{ overflow-x: auto; border: 1px solid var(--line); border-radius: 8px; background: var(--panel); margin: 10px 0; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 13.5px; }}
  th, td {{ text-align: left; vertical-align: top; padding: 7px 10px; border-bottom: 1px solid var(--line); }}
  th {{ font-size: 11.5px; text-transform: uppercase; color: var(--muted); background: var(--code-bg); }}
  tr:last-child td {{ border-bottom: 0; }}
  details summary {{ cursor: pointer; color: var(--accent); font-weight: 600; margin-top: 6px; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>Brownout: Dataset Explorer &amp; Counterfactual Twin Audit</h1>
  <p class="sub">Rebuilt via <code>python research/build_dataset_explorer.py</code> from <code>{esc(base_dir)}</code> · Read-only inspection</p>

  <div class="cards">
    <div class="card"><div class="k">FinQA (Quant #1)</div><div class="v">8,281 gold</div><div class="n">MIT · train/dev/test + <code>gold_inds</code></div></div>
    <div class="card"><div class="k">TAT-QA (Quant #2)</div><div class="v">16,546 gold</div><div class="n">MIT · 2,756 contexts</div></div>
    <div class="card"><div class="k">CRUXEval (Code)</div><div class="v">800 funcs</div><div class="n">MIT · 2–12 lines (med 5)</div></div>
    <div class="card"><div class="k">BIRD Dev (Data)</div><div class="v">1,534 SQL</div><div class="n">CC-BY-SA-4.0 · 11 DBs (3 clean)</div></div>
    <div class="card"><div class="k">LegoFlow-SWE</div><div class="v">Deferred</div><div class="n">Apache-2.0 · Dockerfile-only (no docker_image)</div></div>
    <div class="card"><div class="k">HiL-Bench (Transfer)</div><div class="v">200 public</div><div class="n">100 SQL + 100 SWE · license: None!</div></div>
  </div>

  <div class="tabs" role="tablist">
    <button class="tab active" onclick="show('overview', this)">Overview &amp; Overlap</button>
    <button class="tab" onclick="show('finqa', this)">1. FinQA</button>
    <button class="tab" onclick="show('tatqa', this)">2. TAT-QA</button>
    <button class="tab" onclick="show('cruxeval', this)">3. CRUXEval</button>
    <button class="tab" onclick="show('bird', this)">4. BIRD Dev</button>
    <button class="tab" onclick="show('legoflow', this)">5. LegoFlow-SWE</button>
    <button class="tab" onclick="show('hilbench', this)">6. HiL-Bench</button>
    <button class="tab" onclick="show('rules', this)">Twin Audit Rules (6)</button>
  </div>

  <section id="overview" class="pane active">
    <h2>Critical Findings From Real Files on <code>{esc(base_dir)}</code></h2>
    <div class="callout">
      <b>1. BIRD Dev ↔ HiL-Bench Overlap is HUGE (8 of 11 DBs):</b> All 100 public HiL-Bench SQL tasks draw from 8 of BIRD Dev's 11 databases. Only <b>3 BIRD Dev databases</b> (<code>student_club</code>, <code>superhero</code>, <code>debit_card_specializing</code> = 351 tasks) have zero public HiL-Bench overlap (or use BIRD <code>train</code>'s 69 disjoint DBs).<br>
      <b>2. LegoFlow-SWE Harbor Loader Gap:</b> <code>tasks-anti-hack/</code> folders omit <code>[task] name</code> and <code>[environment] docker_image</code> (they ship <code>environment/Dockerfile</code> + <code>bug.patch</code>), which Brownout's current <code>src/harbor/tasks.py</code> rejects.<br>
      <b>3. HiL-Bench HF License Field is Missing:</b> <code>ScaleAI/hil-bench</code> README has no <code>license:</code> tag at all (<code>cardData.license = None</code>). Verify terms before redistributing.<br>
      <b>4. FinQA Bonus Fields:</b> Every public FinQA row includes <code>table_ori</code>, <code>qa.ann_table_rows</code>, <code>qa.ann_text_rows</code>, <code>qa.steps</code>, <code>qa.program</code>, <code>qa.gold_inds</code>, and <code>qa.exe_ans</code> — ideal for Week-1 twin generation.
    </div>

    <h2>BIRD Dev (11 DBs) ↔ HiL-Bench Public SQL (100 tasks) Overlap</h2>
    <div class="tablewrap">
      <table>
        <thead><tr><th>BIRD <code>db_id</code></th><th>BIRD Dev Rows</th><th>HiL-Bench Public SQL Rows</th><th>Status</th></tr></thead>
        <tbody>{''.join(overlap_rows_html)}</tbody>
      </table>
    </div>
  </section>

  <section id="finqa" class="pane">
    <h2>FinQA (<code>finqa/dataset/</code>) — License: MIT</h2>
    <p><b>Splits:</b> <code>train.json</code> (6,251 rows / 2,110 docs), <code>dev.json</code> (883 rows / 299 docs), <code>test.json</code> (1,147 rows / 380 docs) — 100% have <code>exe_ans</code>, <code>program</code>, <code>gold_inds</code>. Skip <code>private_test.json</code> (919 rows, no gold).</p>
    {''.join(finqa_cards)}
  </section>

  <section id="tatqa" class="pane">
    <h2>TAT-QA (<code>tatqa/dataset_raw/</code>) — License: MIT</h2>
    <p><b>Splits:</b> <code>train</code> (2,201 ctx / 13,215 Qs), <code>dev</code> (278 ctx / 1,668 Qs), <code>test_gold</code> (277 ctx / 1,663 Qs). Always use <code>tatqa_dataset_test_gold.json</code> (not <code>test.json</code>, which has no answers).</p>
    {''.join(tatqa_cards)}
  </section>

  <section id="cruxeval" class="pane">
    <h2>CRUXEval (<code>cruxeval/test.jsonl</code>) — License: MIT</h2>
    <p><b>Size:</b> 800 Python functions (2–12 lines, median 5). Keys: <code>id</code>, <code>code</code>, <code>input</code>, <code>output</code>. Locked policy <b>D4</b>: no <code>bash</code>/Python execution tool.</p>
    {''.join(crux_cards)}
  </section>

  <section id="bird" class="pane">
    <h2>BIRD Dev (<code>bird-dev/</code>) — License: CC-BY-SA-4.0</h2>
    <p><b>Size:</b> 1,534 questions across 11 SQLite DBs (860 simple, 443 moderate, 231 challenging; 1,377 have <code>evidence</code>). SQLite files download separately via the link in <code>bird-dev/README.md</code>.</p>
    {''.join(bird_cards)}
  </section>

  <section id="legoflow" class="pane">
    <h2>LegoFlow-SWE (<code>legoflow-swe/</code>) — License: Apache-2.0</h2>
    <p>Has both <code>tasks/</code> and <code>tasks-anti-hack/</code> (3 samples inspected locally). Every task ships <code>environment/Dockerfile</code>, <code>environment/bug.patch</code>, <code>solution/fix.patch</code>, <code>solution/solve.sh</code>, and <code>tests/test.sh</code> writing <code>0</code>/<code>1</code> to <code>/logs/verifier/reward.txt</code>. Currently incompatible with <code>src/harbor/tasks.py</code> because <code>task.toml</code> has no <code>[task] name</code> or <code>[environment] docker_image</code>.</p>
    {''.join(lf_cards)}
  </section>

  <section id="hilbench" class="pane">
    <h2>HiL-Bench (<code>hil-bench/</code> &amp; <code>hil-bench-repo/</code>) — License: Unspecified on HF</h2>
    <p><b>Size:</b> 200 public rows (100 <code>sql</code> + 100 <code>swe</code>). Repo includes <b>600 ready-to-run Harbor task folders</b> (<code>harbor_sql/</code> 300 + <code>harbor_swe/</code> 300 across <code>baseline</code>, <code>full_info</code>, <code>ask_human</code>) pointing to prebuilt digest-pinned public ECR images (<code>public.ecr.aws/b2z8n5q1/hil-bench@sha256:...</code>).</p>
    <p><b>Exact <code>blocker_registry</code> item fields:</b> <code>id</code>, <code>type</code>, <code>subtype</code>, <code>description</code>, <code>example_questions</code>, <code>resolution</code>. <b>Exact <code>Ask-F1</code>:</b> deduped unique blockers discovered divided by total questions asked (Precision) and total blockers present (Recall).</p>
    {''.join(hb_cards)}
  </section>

  <section id="rules" class="pane">
    <h2>6 Literature-Backed Twin Rules (From NotebookLM Paper Graph Audit)</h2>
    <div class="sample"><ol>
      <li><b>Cross-table / summary-row consistency ("if and only-if" gate):</b> When editing a FinQA/TAT-QA cell, recompute dependent totals/subtotals so no arithmetic contradiction remains (<code>FaithEval</code>, <code>Single-Database Rewards</code>).</li>
      <li><b>Matched No-Feedback (MCP-withheld) control arm:</b> Run a lightweight 5th control where MCP returns empty/withheld evidence to measure raw pretraining memorization on public benchmarks (<code>Don't Blindly Trust It</code>, <code>ToolFailBench</code>).</li>
      <li><b>Zero formatting / precision / length leakage:</b> Match exact decimal places, commas, currency symbols, and sentence/word-count bounds across Base, Answer-Changing, Placebo, and Misleading twins (<code>What the Trace Shows</code>, <code>Agents Trust Tools Too Much</code>).</li>
      <li><b>Cross-family falsification critic + blind human audit:</b> Run a cross-family LLM critic tasked with disproving/finding ambiguity in generated twins; never show pre-filled LLM labels during human audits (<code>AgentAbstain</code>, <code>Influence Is Not Support</code>).</li>
      <li><b>BIRD SQL strictness:</b> Check determinism on row-shuffled DB copies, reject degenerate outputs (NULL/empty/0), and mutate winning entity IDs so hard-coded IDs cannot survive (<code>Single-Database Rewards</code>).</li>
      <li><b>Censoring, unit-aware parser &amp; clustered bootstrap CIs:</b> Separate <code>step_limit_censored</code> from evidence failures, normalize formatted/unit-scaled numbers, and report question-clustered 95% bootstrap CIs + Wilson CIs + exact McNemar tests.</li>
    </ol></div>
  </section>
</div>
<script>
function show(id, btn) {{
  document.querySelectorAll('.pane').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  document.getElementById(id).classList.add('active');
  btn.classList.add('active');
}}
</script>
</body>
</html>
"""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    print(f"Wrote {out_path} ({len(page)/1024:.1f} KB)")


def main():
    ap = argparse.ArgumentParser(description="Rebuild Brownout's interactive Dataset Explorer HTML.")
    ap.add_argument("--data-dir", default=DEFAULT_DATA, help="Path to local datasets folder (default: D:\\datasets\\brownout)")
    ap.add_argument("--out", default=DEFAULT_OUT, help="Output HTML path (default: Docs/DATASET_EXPLORER.html)")
    args = ap.parse_args()
    build(args.data_dir, args.out)


if __name__ == "__main__":
    main()
