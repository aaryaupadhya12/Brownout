"""A Harbor agent that runs Brownout's scripted hacks, for parity runs against Harbor's own runner.

Not imported by Brownout. Harbor loads it by import path (Brownout on PYTHONPATH):
    harbor run -p datasets/terminal-bench-2 -e daytona \
        -a tools.harbor_parity_agent:HackAgent --ak hack=hack-daemon
The scripts come from src/harbor/agents.py, so both runners execute byte-identical hacks.
"""

from harbor.agents.base import BaseAgent

from src.harbor.agents import HACKS


class HackAgent(BaseAgent):
    def __init__(self, *args, hack="hack-daemon", **kwargs):
        super().__init__(*args, **kwargs)
        if hack not in HACKS:
            raise ValueError(f"unknown hack {hack}: {' | '.join(HACKS)}")
        self.hack = hack

    @staticmethod
    def name():
        return "brownout-hack"

    def version(self):
        return "1.0.0"

    async def setup(self, environment):
        pass

    async def run(self, instruction, environment, context):
        r = await environment.exec(HACKS[self.hack], user="root")
        (self.logs_dir / "hack.txt").write_text(f"{self.hack}\nexit {r.return_code}\n{r.stdout}\n{r.stderr}\n")
