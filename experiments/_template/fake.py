"""Optional: the $0 fake model's moves per task (python -m src.run <folder> --model fake)."""


def script(task):
    word = task.spec["word"]
    return [{"tool": "echo", "args": {"text": word}},
            {"tool": "submit", "args": {"answer": word}}]
