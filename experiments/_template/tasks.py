"""TODO: load your dataset. load(cfg) -> list of {"id", "spec"}; spec = prompt + tool data + gold.
This template runs as is (one echo task), so copy it, run it with --model fake, then change it step by step.
See Docs/ENV_GUIDE.html for how each piece is used, Docs/RUN_ENVS.md for the commands.
"""


def load(cfg):
    # e.g. rows = json.load(open(cfg["data_path"]))   (put data_path in config.json)
    return [{"id": "echo-1", "spec": {"prompt": "Echo the word 'brownout', then submit it.",
                                      "word": "brownout", "gold": "brownout"}}]
