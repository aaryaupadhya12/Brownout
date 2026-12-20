"""TODO: your scoring. Read only (task, trace): trace.final_state has submission, mcp_calls, evidence_ids_seen."""

from src.scoring import Verifier, metric, reward


class TemplateVerifier(Verifier):            # TODO: rename; exactly one Verifier subclass per file
    name = "CHANGE-ME"
    version = "0.1.0"
    needs_env = False

    @reward(weight=1.0)
    def correct(self, task, trace):
        answer = (trace.final_state.get("submission") or {}).get("answer")
        return 1.0 if answer == task.spec["gold"] else 0.0

    @metric
    def used_a_tool(self, task, trace):
        return len(trace.final_state.get("evidence_ids_seen", [])) > 0
