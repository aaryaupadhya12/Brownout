# Brownout: rules for every agent working in this repo (Antigravity, Claude Code, others)

Two bibles govern this repo. Read the one for your side before changing anything:
- `RESEARCH_BIBLE.md`: research scope, datasets, metrics and the role split. Antigravity (Research Advisor) maintains it.
- `PROD_BIBLE.md`: how production code changes. It wins on how code changes; the research bible wins on scope.

## Production code (PROD_BIBLE.md, Part I)
- Every production capability, small ones included, is a case in `configs/prod_cases.json` with entry points,
  tests, a version and a changelog. Run `python tools/prod_bible.py status` to see them.
- Extend, don't rewrite. Never delete a case; retire it with a reason. When behaviour changes, bump the case's
  version and add a changelog line in the same commit.
- Don't call anything working without running `python tools/prod_bible.py check --run-tests`.
- Don't route around the hooks (`--no-verify`, or editing the registry to make a check pass).

## Branches (PROD_BIBLE.md, rule 9)
- `dev`, `main` and origin belong to the user. Never commit, merge, pull, rebase or reset on `dev` or `main`,
  and never check them out.
- Work on your own branch: `antigravity/<topic>` for Antigravity, `aarya/<topic>` for Claude Code.
- Claude Code may push its own `aarya/<topic>` branches by name; Antigravity does not push. No agent opens or
  merges pull requests: the user merges into `dev` weekly and releases a stable version every Saturday morning.
- Never force-push and never delete a branch. Local agent branches are the record of what changed, so the
  user can roll back any change.

## Catching up on the other agent (long-horizon work)
- At the start of a session, and before picking up work the other agent touched, run
  `python tools/agent_monitor.py brief`. It lists what each agent ran and edited, which production cases they
  touched, anything a hook denied or flagged, both bibles' open "Next step" lines, and every agent branch.
- Hand off through the bibles: record decisions and the next step in your bible's Part III, so the brief shows them.
- The user watches both agents live with `python tools/agent_monitor.py` (a local page). Anything flagged there
  goes to the user; don't act on it yourself.

## Enforcement
Hooks enforce these rules for both agents. Antigravity: `.agents/hooks.json` (git-ignored; write it with
`python tools/prod_bible.py install-agy-hooks`). Claude Code: `.claude/settings.json`. Git: `.githooks/`
(post-commit rebuilds `logs/prod/dashboard.html`; pre-push blocks a lost case). A denied command shows the
rule it broke.
