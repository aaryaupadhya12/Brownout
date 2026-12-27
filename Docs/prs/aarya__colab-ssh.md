# Colab GPU over the Colab CLI, with telemetry (gpu-ssh-adapter 1.1.0)

Branch `aarya/colab-ssh` into `dev`. Cut from `origin/main` at 6656777. Independent of `aarya/brownout-site`
(no shared files).

## Summary
You asked to onboard Colab ssh for Brownout: through WSL (safer), sending only the code jobs need, with
telemetry commands, versioning, bible protocols and docs, and a run before finishing.
- **Connection:** Google's official `colab ssh` (Colab CLI, Linux/macOS only) runs inside WSL as the
  `ProxyCommand` of one ssh alias. The existing `brownout gpu` workflow keeps working on Windows unchanged.
- **Setup and health:** `doctor` checks WSL, the CLI, the key type (ed25519/ecdsa), the ssh config via `ssh -G`,
  the agent, the target and runtimes. `ssh-config` prints the config block. `colab sessions|status|usage|version`
  is a read-only passthrough; `new`/`stop` are refused, because runtimes cost money and stay yours to start.
- **Closed source:** `push` sends only `src train tools configs experiments tests Clients splits`,
  `requirements.txt` and `LICENSE`. No docs, research, site or bibles unless sent with `--with`.
- **Telemetry:** every job samples `nvidia-smi` (busy %, memory, temperature, power, clocks, P-state, slowdown
  reasons) and the host (load, RAM, disk) into CSVs on the box. `top [--watch]` gives a live view; `stats <job>`
  copies them home and summarizes them with plain-language warnings (idle GPU, near out-of-memory, heat,
  slowdowns, RAM, disk).
- **Results:** `pull` checks every file against the box's `sha256sum` (exit 4 on a mismatch, logged in
  `pulls.jsonl`). `run --pull` pulls automatically when the job ends.
- **Versioning:** `VERSION = "1.1.0"` in `tools/gpu.py` matches the case version. It is stamped on every push,
  job record and telemetry file, and `check` warns when the box runs a different adapter version.
- **Docs and rules:** `Docs/COLAB_GPU.md` covers setup, the commands, telemetry fields, the GPU protocol (who
  starts runtimes, no secrets, closed source, no Drive, results are records, traceability), security notes,
  troubleshooting and the version history.

Commits:
- 5aa5e35 gpu_test: keep the original test name (preflight counts a rename as a removed test)
- 76ee3b6 PR description for aarya/colab-ssh (CICD_BIBLE.md rule 3)
- d9ce975 Colab GPU over the Colab CLI, with telemetry (gpu-ssh-adapter 1.1.0)

## Production cases
- gpu-ssh-adapter 1.1.0 (was 1.0.0, still experimental): Colab CLI through WSL, doctor/ssh-config/colab, push
  only job code, per-job telemetry with top/stats, sha256-verified pull and `run --pull`, version stamps,
  `Docs/COLAB_GPU.md`. All 1.0.0 entry points are kept.

## Tests
`python tools/prod_bible.py check --run-tests` on d9ce975 (before this file):

    Ran 210 tests in 22.814s

    OK (skipped=1)
    prod bible: 17 cases at working tree vs 6656777b: ok

`tests/gpu_test.py` has 10 tests (the original test names are all kept), passing 6 runs in a row. New ones cover: the push allowlist and secrets,
the ssh config (through WSL, no `--rm`, `IdentitiesOnly`), key types, the read-only passthrough, manifest
parsing and tamper detection, summary warnings, the `top` view, and telemetry recorded, copied and summarized
through the fake ssh.

End-to-end run (scratch script, fake ssh into a local folder, everything else real):
- `push`: the real repo, 201 files and 429 KiB; on the box only `Clients configs experiments requirements.txt
  splits src tests tools train LICENSE`.
- `check`: saw the GPU, Python 3.14, and the pushed commit and adapter.
- `run --sample 1 --pull runs/exp01 -- python3 -m src.run experiments/example_lookup --model fake`: a real
  episode, reward 1.0 on both tasks, exit 0. The telemetry summary printed, and the pull was sha256-verified 2/2.
- `jobs`, `stats --local` and `top`: all correct.
- A deliberately bad env name: the job's error was shown, exit 1, and the pull said why it failed.

`brownout gpu doctor` on this PC: exit 3, naming exactly the four setup steps still to do (WSL, Colab CLI,
key, target).

## Security
- `PROD_BIBLE.md`: one Part II tool row and one Part III log entry. Part I (the locked rules) is unchanged.
- `configs/prod_cases.json`: gpu-ssh-adapter 1.0.0 to 1.1.0, with entry points added (none removed) and a
  changelog entry. No other case is touched.
- What the code itself does:
  - Runs `ssh` with fixed options (`BatchMode`, timeouts). Remote values are `shlex`-quoted; job and session
    names are pattern-checked; host aliases can't start with `-`.
  - Runs `wsl.exe ... bash -lc 'exec colab "$@"'` with arguments passed as argv, never interpolated into a
    shell line.
  - `ssh -G` only reads the config. Pulled tars are extracted with `filter="data"` (no absolute paths, `..` or
    devices).
- The suggested ssh config turns off host-key checking for the Colab alias only. Each runtime is a new machine,
  and the trust comes from Google's authenticated WebSocket. This is explained in the block itself and in the
  docs.

## Antigravity sync
- `antigravity/research-explorer`: 31 commits not on this branch (research docs and the site); it shares no
  files with this branch.
- No files changed by both.

## Not verified
- **No real Colab runtime yet.** That needs WSL (admin plus a reboot), `colab login` with your Google account,
  and compute units, which are yours.
- **On the first real run, check:**
  - that the CLI connects (`doctor`);
  - that tar streams pass through `wsl.exe` intact (the sha256 check will show it);
  - that Colab keeps a runtime alive while only background jobs run (docs don't say);
  - the real `nvidia-smi` field names on Colab's driver (the sampler falls back if one is missing);
  - that `/dev/null` as `UserKnownHostsFile` works with Windows OpenSSH.
- **Not exercised in tests:** `run` following a still-running job (`tail -f --pid`) and `top --watch`; both
  were run only for finished jobs and single frames.

The full pre-push hook (prod bible, CI/CD gate, preflight) passes on 5aa5e35: 0 secrets, 0 removals, 0 new
test failures, 248/248 frozen tests.

## Rollback
Revert the merge commit on `dev` (`git revert -m 1 <merge-sha>`). 1.0.0 commands and arguments are unchanged.
The only behaviour change to existing commands is that `push` sends fewer files. If a job needs something
more, add it with `--with` or to `PUSH_DIRS`.
