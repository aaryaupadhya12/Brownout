---
name: brownout-cicd
description: Brownout's CI/CD gate (CICD_BIBLE.md). Use BEFORE any git pull, merge, push, or handing over a branch for a PR in the Brownout repo, and whenever the user asks to ship, push, release, sync with Antigravity, or check for security risks. Runs the incoming check, the sync with Antigravity, the security scan, the PR description and the final gate, in that order.
argument-hint: [incoming <ref> | push | sync]
---

# /brownout-cicd

Brownout's rule for anything coming in or going out of the repo. Read `CICD_BIBLE.md` Part I once per session;
this skill is the checklist. Anything a step flags goes to the user: don't delete, rewrite or "fix" other people's
work to make a check pass, and never set `BROWNOUT_GATE_WAIVER` or use `--no-verify`.

## Before a pull or merge

1. `git fetch origin` (never `git pull`; git-guard denies it).
2. `python tools/cicd_gate.py incoming <ref>` (for example `origin/dev` or `antigravity/<topic>`).
   - Exit 0: merge with `git merge <ref>`.
   - Exit 3: stop. Show the user the flagged files (hooks, settings, skills, the bible tooling, dependencies,
     verifiers) and the diffs for them (`git diff HEAD...<ref> -- <path>`). Merge only after the user says so.
   - Exit 1: don't merge. Tell the user what it found (a secret or a forbidden file).

## Before a push

Work on your own branch (`aarya/<topic>` for Claude Code) in your own worktree, never the shared folder's branch.

1. `python tools/prod_bible.py check --run-tests` and keep the last lines (the PR pastes them).
2. `python tools/cicd_gate.py sync`: what Antigravity has that you don't, the files you both changed, and the
   week's monitor alerts. Read `python tools/agent_monitor.py brief` if Antigravity touched the same area.
3. `python tools/cicd_gate.py security`: fix anything blocked; for each ACK line, know why it is safe.
4. `python tools/cicd_gate.py pr-template`, then fill in every TODO in `Docs/prs/<branch>.md`:
   Summary, Production cases (name each with its version), Tests (paste), Security (each acknowledged path and
   why it is safe), Antigravity sync (each shared file and how the changes fit), Not verified, Rollback.
   Write it for the user reviewing it, plainly; it becomes the GitHub PR description and the week's release notes.
5. Commit the PR file on the branch, then `python tools/cicd_gate.py check` until it says PASS.
6. Push by name: `git push -u origin aarya/<topic>` (Claude Code only; Antigravity never pushes). The pre-push
   hook runs the gate again. If it blocks, read why and fix it; don't retry blindly.
7. Tell the user: the branch, the PR file path, what was not verified. The user opens and merges the PR (weekly
   into `dev`; a stable release every Saturday morning).

## Report

Short: what you ran, what the gate said, anything flagged for the user, and what was not verified.
