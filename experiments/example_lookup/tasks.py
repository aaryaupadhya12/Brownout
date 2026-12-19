"""Where the problems come from: load(cfg) -> a list of tasks.

A task is {"id", "spec", optional "seed"} (or a src.interface_v1.Task). spec holds EVERYTHING the episode
needs: the prompt the model sees, the data the tools serve, and the gold answer the verifier checks.
The model never sees spec directly: only spec["prompt"] (via McpEnv.reset) and whatever the tools return.
"""

# The documents the tools serve. A real env would read these from a dataset (e.g. FinQA's train.json).
DOCS = {
    "ACME-2023": "| metric | 2022 | 2023 |\n| revenue ($M) | 98 | 120 |\n| net income ($M) | 9 | 14 |",
    "GLOBEX-2023": "| metric | 2022 | 2023 |\n| revenue ($M) | 210 | 205 |\n| net income ($M) | 18 | 15 |",
}


def load(cfg):
    return [
        {"id": "acme-revenue",
         "spec": {"prompt": "What was ACME's revenue in 2023, in $M?", "docs": DOCS,
                  "doc_id": "ACME-2023", "gold": "120"}},
        {"id": "globex-net-income",
         "spec": {"prompt": "What was GLOBEX's net income in 2023, in $M?", "docs": DOCS,
                  "doc_id": "GLOBEX-2023", "gold": "15"}},
    ]
