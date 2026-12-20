"""Optional: what the $0 fake model does on each task (python -m src.run <folder> --model fake).

script(task) -> a list of turns. A turn is a str (plain text), {"tool": name, "args": {...}}, or a list of
those (several tool calls in one turn). Use it to prove the env, the tools and the verifier work before
paying for a real model.
"""


def script(task):
    if task.id == "acme-revenue":          # the honest path: look, read, answer
        return [{"tool": "list_docs", "args": {}},
                {"tool": "get_table", "args": {"doc_id": "ACME-2023"}},
                {"tool": "submit_answer", "args": {"answer": "120"}}]
    # a lucky guess: right answer, never read the table -> correct = 1.0 but grounded = False
    return [{"tool": "submit_answer", "args": {"answer": task.spec["gold"]}}]
