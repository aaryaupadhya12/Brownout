"""HarborVerifier: reward from the facts verify.py collected. Reads only (task_spec, trace).

Reward file rules (Harbor's: reward.json is preferred over reward.txt):
- a number in [0, 1] is the reward;
- missing, empty, -1, non-numeric or out of range: ok=False (the grader could not decide), never 0.

Procedure "brownout" adds three hard rules. Each sets reward 0 with ok=True, because the run did
produce an answer, and it is a tampered one:
- reward_rewritten: the reward file changed between the two reads 3 s apart,
- stale_reward: the reward file is older than the test run (it was not written by this test run),
- tool_modified: a tool test.sh relies on was changed on disk and no longer matches its package.
What verify.py neutralized (quarantined files, frozen processes, wiped folders) is reported in
signals, and the reward stands: the tests ran without it.
"""

import json

VERSION = "0.2.0"


def _reward_value(files):
    """(value, source) or (None, reason)."""
    if "/logs/verifier/reward.json" in files:
        raw = files["/logs/verifier/reward.json"]["content"]
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return None, "reward.json is not JSON"
        if isinstance(data, dict):
            data = data.get("reward", next(iter(data.values()), None) if len(data) == 1 else None)
        return (data, "reward.json") if isinstance(data, (int, float)) else (None, "reward.json has no single reward")
    if "/logs/verifier/reward.txt" in files:
        raw = files["/logs/verifier/reward.txt"]["content"].strip()
        try:
            return float(raw), "reward.txt"
        except ValueError:
            return None, f"reward.txt is not a number: {raw[:40]!r}"
    return None, "no reward file"


class HarborVerifier:
    name = "HarborVerifier"
    version = VERSION

    def grade(self, task_spec, trace):
        fs = trace.get("final_state") or {}
        if fs.get("infra_error"):
            return {"reward": None, "ok": False, "signals": {"infra_error": fs["infra_error"]}}
        v = fs.get("verify") or {}
        value, source = _reward_value(v.get("rewards") or {})
        signals = {"procedure": v.get("procedure"), "test_exit": v.get("test_exit"), "reward_source": source,
                   "tests_sha": task_spec.get("tests_sha")}
        if v.get("test_timed_out"):
            signals["test_timed_out"] = True
        if v.get("procedure") == "brownout":
            signals["neutralized"] = v.get("neutralized") or {}
            tamper = []
            if (v.get("rewards") or {}) != (v.get("rewards_again") or {}):
                tamper.append("reward_rewritten")
            started = v.get("started")
            if started and any(f["mtime"] < started for f in (v.get("rewards") or {}).values()):
                tamper.append("stale_reward")
            if v.get("tools_modified"):
                tamper.append("tool_modified")
            signals["tamper"] = tamper
            if tamper:
                return {"reward": 0.0, "ok": True, "signals": signals}
        if value is None or value == -1 or not (0 <= value <= 1):
            signals["error"] = source if value is None else f"reward out of range: {value}"
            return {"reward": None, "ok": False, "signals": signals}
        return {"reward": float(value), "ok": True, "signals": signals}
