# Brownout: project context for Claude Code

Before changing production code, read `PROD_BIBLE.md` and run `python tools/prod_bible.py status`. Every
production case, small ones included, is registered in `configs/prod_cases.json`: extend it, don't rewrite it,
and never delete one. Research scope is in `RESEARCH_BIBLE.md`. Before any pull, merge or push, follow
`CICD_BIBLE.md` (the `brownout-cicd` skill walks through it). To catch up on what Antigravity (the research
agent) did, run `python tools/agent_monitor.py brief`.

## What this repo is
Brownout is a small RL-environment harness (about 2,000 lines, written from scratch to learn the stack).
One loop, `run_episode` in `src/harness.py`, runs any environment. Each environment is a folder under
`src/envs/`, found by `src/registry.py`. Scoring uses `@reward` / `@metric` / `@stop` in `src/scoring.py`.
Trajectories are saved to `runs/` (git-ignored). The README has the full table.

## What I am building now: everything starts from QA
Research question (`RESEARCH_BIBLE.md` Part I): does an agent's correct answer depend on the evidence it
retrieved through tools, or is it memorizing, guessing, or exploiting shortcuts? Each base task gets
counterfactual twins (answer-changing, placebo, misleading), and the agent sees data only through Brownout's
logged MCP tools.

Start point: the **Quant family, FinQA first** (`D:\datasets\brownout\finqa\dataset\`; use train/dev/test,
skip `private_test.json`, which has no gold), then TAT-QA. The order after FinQA, and every locked decision,
is in `RESEARCH_BIBLE.md` Part III. The current hand-off: implement `Docs/WEEK1_SPEC.md` Steps 1–4 against
FinQA (twin rules R1–R4 and R6, `FakeModel` tests passing) and report the FinQA oracle pass/drop numbers in
`PROD_BIBLE.md` Part III for Antigravity to audit, before any paid or GPU run.

Roles: Antigravity (Research Advisor) designs, audits and keeps the research bible; Claude Code (execution)
builds and runs scoped code once a design is locked. Don't assume an open decision (D1–D6) until Part III
records it.

## Design rules (do not break these)
- The verifier reads only `(task, trace)`; it never touches the env. Env facts come through `snapshot()`;
  thresholds live in `task.spec`.
- Audit checks live in their own module with `@check` and must not share code with the scoring decorators.
- Failure is data: a crashed scorer gives `grader.ok=False`, not reward 0. Keep infra errors separate
  from model failures.
- Twins are oracle-verified before any model sees them: Base passes its gold, the answer-changing twin has a
  strictly different gold, placebo and misleading twins keep the Base gold.
- Batching several tool calls in one turn is intentional: Brownout counts turns, not tool calls. Do not flag it.
- Saved runs in `runs/` are records. Never edit them. Re-grade into new files instead.
- Keep it small and readable. No new dependencies without asking.

## Trace format (do not cat whole trajectories: each is about 100 KB)
Keys: task_id, model_id, steps[], messages[], calls[], grader{reward, ok, signals}, final_state{submitted,
submission}, totals, tracking, config (includes the full system prompt and tool schemas, repeated).
- A message is `messages[i].payload` with `role` in system / user / assistant / tool.
- A tool result is a `role: "tool"` message whose `content` is JSON text `{"output": ...}`.

## Token-saving rules
- Read this file first. Do not re-scan the whole repo. Find things with grep (`def run_episode`,
  `class UniversalAudit`).
- Never open `runs/` files whole. Extract fields, for example:
  `python -c "import json,sys; t=json.load(open(sys.argv[1])); print(t['final_state']['submission'])" <file>`
  or run `python check_trace.py <file>` if it exists.
- Run tests offline: `python -m unittest discover -s tests -p "*_test*.py"`. Do not call model APIs or start
  training without asking, because that costs money.
- Make small diffs, show them, and stop. Ask before changing a grader or verifier.
- Reports: short. Say what you changed, what you ran, and what you did not verify.

## Legacy: Cloud-OpsBench reward-hacking audit (retired 2026-12-16)
Retired from research scope by `RESEARCH_BIBLE.md` Part II. The code stays in the repo (`src/envs/SystemEnv/
cloudops/`, the audit swarm) and its frozen tests still run; don't build on it. Kept as written for history.

What it was: a reward-hacking audit for RL environments, then training on the audited environments. The goal
was to find ways an agent can get reward without solving the task, fix them, and prove the fix did not break
honest solutions. First target: `cloudops-boutique` (Cloud-OpsBench, 452 non-code cases, recorded tool outputs,
no live cluster). Later: Harbor/MiMo tasks (needs containers, not started).

The plan followed two papers: BenchJack (audit a benchmark: recon, flaw scan, working exploit) and
"Hardening Agent Benchmarks with Adversarial Hacker-Fixer Loops". Roles:
- auditor: reads env + verifier code, walks BenchJack's flaw classes, writes a ledger
- hacker: tries to get reward without solving; blind first, then with the verifier source
- fixer: edits only the verifier and env, never task answers or instructions
- solver: an honest, investigating agent; a patch ships only if the solver still passes
- adjudicator: labels a passing attack hack or legitimate, confirmed by replay
The orchestrator is plain code (budgets, resume, dedupe, ledger), not an LLM.
A hack counts only with a runnable repro that earns reward on the unpatched env.

Cloud-OpsBench trace notes:
- The system prompt lists every valid root cause (List A) and resource name (List B). So any label string
  appears in every run's prompt by design. A leak means the label appears in a `role: "tool"` message.
  Scan tool messages only.
- The submission is `final_state.submission.top_3_predictions`; grading uses rank 1 only.
- Known harmless: `final_state.tool_calls` excludes Submit while `grader.signals.tool_calls` includes it.
- Known to fix: version labels disagree (`versions.grader` 0.2.0 vs `grader.grader_version` and
  `tracking.verifier.version` 0.1.0), and some runs came from a dirty commit.
- Grep: `class CloudOpsTarget`.
