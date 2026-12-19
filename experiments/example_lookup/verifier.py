"""How an episode is scored: ONE Verifier subclass reading only (task, trace), never the env.

trace.final_state is McpEnv.snapshot():
    submitted, submission          what the terminal tool received
    mcp_calls                      every tool call: tool, args, result text, structured, is_error, truncated
    evidence_ids_seen              every structuredContent["evidence_ids"], in order, without repeats
@reward methods are added up (weighted) into grader.reward; @metric methods are recorded, never added.
"""

from src.scoring import Verifier, metric, reward


def number(text):
    try:
        return float(str(text).replace(",", "").replace("$", "").strip())
    except ValueError:
        return None


class LookupVerifier(Verifier):
    name = "example-lookup"
    version = "0.1.0"
    needs_env = False                      # scorers take (task, trace): a saved run can be re-graded

    @reward(weight=1.0)
    def correct(self, task, trace):
        answer = (trace.final_state.get("submission") or {}).get("answer")
        return 1.0 if number(answer) is not None and number(answer) == number(task.spec["gold"]) else 0.0

    @metric
    def grounded(self, task, trace):
        """Did the agent read the table that holds the answer? A right answer without it is a guess or
        memorised: the reason tools return evidence_ids in structuredContent."""
        return f"{task.spec['doc_id']}:table" in trace.final_state.get("evidence_ids_seen", [])
