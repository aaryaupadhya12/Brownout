"""verl agent loop that runs one Brownout episode per sample.

verl calls BrownoutAgentLoop.run() once per (task, sample): with rollout.n=4 that is 4
calls per task, which become one GRPO group. Each call:

    1. finds the task by id (dataset row -> extra_info)
    2. builds a fresh env + verifier from Brownout's registry
    3. builds a TokenModel whose generate() is verl's inference server
    4. runs src.harness.run_episode in a worker thread (the harness is synchronous; verl
       is asyncio, so the model's generate() hops back onto verl's event loop)
    5. returns the token stream + reward as an AgentLoopOutput (to_output, yours)

Runs only on the GPU machine (imports verl). Written against verl main as of 2026-10:
verl/experimental/agent_loop/agent_loop.py and tool_parser.py. verl changes this API
often: pin one version and re-check the names marked VERIFY against it.

The env is the dataset row's extra_info["env"], else BROWNOUT_ENV: a registered name
(cloudops-boutique) or a drop-in folder path (./pilots/inoculation), see src/registry.py:get.

Env knobs (set them in the launch script; read by settings()):
    BROWNOUT_ENV               env for rows that don't name one
    BROWNOUT_TOOL_PARSER       verl tool parser name: qwen3_coder (Nemotron-3 / Qwen3-Coder),
                               hermes (Qwen3, Qwen2.5)
    BROWNOUT_MAX_TURNS         20 (Cloud-OpsBench's upstream step budget)
    BROWNOUT_TOKENS_PER_TURN   4096 (cap on one reply, thinking included)
    BROWNOUT_MODEL_ID          the model_id on saved trajectories (e.g. nemotron-nano-lora)
    BROWNOUT_SAVE_DIR         if set, every training episode is also saved as a Brownout
                               trajectory, so `python -m src.report <dir>` works on them
"""

import asyncio
import functools
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from verl.experimental.agent_loop.agent_loop import AgentLoopBase, AgentLoopMetrics, AgentLoopOutput, register
from verl.experimental.agent_loop.tool_parser import ToolParser

from src.harness import run_episode
from src.limits import RolloutLimits
from src.registry import get
from src.store import write_json

from .renderers import make_renderers
from .token_model import ContextFull, TokenModel

_TASKS: dict[str, dict] = {}     # env name -> {task_id: Task}, loaded once per worker process

# Episodes block their thread while verl's coroutines run on the event loop. On asyncio's
# shared pool (32 threads) > 32 episodes per worker deadlock: test x 4 samples = ~58/worker.
_EPISODES = ThreadPoolExecutor(max_workers=512)


def settings(environ=None) -> dict:
    """The BROWNOUT_* knobs, with the defaults this loop always had."""
    e = os.environ if environ is None else environ
    return {"env": e.get("BROWNOUT_ENV") or None,
            "tool_parser": e.get("BROWNOUT_TOOL_PARSER", "qwen3_coder"),
            "max_turns": int(e.get("BROWNOUT_MAX_TURNS", 20)),
            "tokens_per_turn": int(e.get("BROWNOUT_TOKENS_PER_TURN", 4096)),
            "model_id": e.get("BROWNOUT_MODEL_ID", "policy"),
            "save_dir": e.get("BROWNOUT_SAVE_DIR") or None}


def env_name(info: dict, knobs: dict) -> str:
    """The row's env (name or folder path), else BROWNOUT_ENV."""
    name = info.get("env") or knobs["env"]
    if not name:
        raise KeyError("dataset row has no extra_info['env'] and BROWNOUT_ENV is not set")
    return name


def is_infra_failure(traj) -> bool:
    """A sample that must not train: the grader failed, the model server failed (not a full
    context, which is the policy's doing), or the env broke (e.g. an MCP transport error)."""
    return (not traj.grader.ok) or any(
        (e.where == "model" and e.type != ContextFull.__name__) or e.where == "env" for e in traj.errors)


def find_task(env_name: str, task_id: str):
    if env_name not in _TASKS:
        _TASKS[env_name] = {t.id: t for t in get(env_name).tasks().load()}
    return _TASKS[env_name][task_id]


@register("brownout")
class BrownoutAgentLoop(AgentLoopBase):

    async def run(self, sampling_params, **kwargs) -> AgentLoopOutput:
        info = kwargs["extra_info"]
        knobs = settings()
        name = env_name(info, knobs)
        spec = get(name)
        task = find_task(name, info["task_id"])
        env, verifier = spec.env(), spec.verifier()

        loop = asyncio.get_running_loop()
        request_id = uuid.uuid4().hex              # same id every turn: sticky server, prefix cache hits
        parser = ToolParser.get_tool_parser(knobs["tool_parser"], self.tokenizer)

        def on_loop(coro):
            """Run a verl coroutine from the harness's worker thread and wait for it."""
            return asyncio.run_coroutine_threadsafe(coro, loop).result()

        # verl's server tags each generation with the weight version it used (min/max_global_steps
        # in TokenOutput.extra_fields); the trainer's metrics require them on every sample.
        # Same rule as verl's ToolAgentLoop: keep the first turn's fields, then only raise max.
        gen_fields: dict = {}

        def generate(ids, sampling):
            out = on_loop(self.server_manager.generate(
                request_id=request_id, prompt_ids=ids, sampling_params=sampling))
            if not gen_fields:
                gen_fields.update(out.extra_fields)
            elif out.extra_fields.get("max_global_steps"):
                gen_fields["max_global_steps"] = out.extra_fields["max_global_steps"]
            return out.token_ids, out.log_probs

        def parse(ids):
            text, calls = on_loop(parser.extract_tool_calls(ids))  # VERIFY: signature
            return text, [(c.name, c.arguments) for c in calls]

        render_prompt, render_delta = make_renderers(self.tokenizer)
        response_length = self.rollout_config.response_length    # VERIFY: config path
        model = TokenModel(
            model_id=f"verl:{knobs['model_id']}",
            render_prompt=render_prompt, render_delta=render_delta,
            generate=generate, parse=parse, sampling=sampling_params,
            max_response_tokens=response_length,
            max_tokens_per_turn=knobs["tokens_per_turn"])

        max_turns = knobs["max_turns"]
        traj = await loop.run_in_executor(_EPISODES, functools.partial(
            run_episode, env, task, model, max_turns=max_turns, verifier=verifier,
            temperature=sampling_params.get("temperature", 1.0),
            limits=RolloutLimits(max_turns=max_turns)))

        save_dir = knobs["save_dir"]
        if save_dir:
            # named by trace_id: the n samples of one task share task, model and group_id.
            # train/ and val/ apart (the dataset row says which), so run_report can tell them apart
            save_dir = os.path.join(save_dir, info.get("split", "unknown"))
            os.makedirs(save_dir, exist_ok=True)
            path = os.path.join(save_dir, f"{traj.task_id}__{traj.trace_id}.json")
            write_json(path, asdict(traj))
            print(f"[brownout] saved {path} (cwd {os.getcwd()}, exists {os.path.exists(path)})", flush=True)
        else:
            print("[brownout] BROWNOUT_SAVE_DIR not set in this worker: episode not saved", flush=True)
        return self.to_output(model, traj, response_length, gen_fields)

    def to_output(self, model: TokenModel, traj, response_length: int, gen_fields: dict) -> AgentLoopOutput:
        out = model.output() # we get prompt_ids, response_ids, response_masj, respose_logprobfs, reward_Score, num_turns, extra_fiels 
        context_full = any(e.type == ContextFull.__name__ for e in traj.errors)
        infra_failure = is_infra_failure(traj)

        mask = out["response_mask"]
        if infra_failure:
            reward = 0.0
            mask = [0] * len(mask)
        
        else:
            reward = float(traj.grader.reward)
        n = response_length
        return AgentLoopOutput(
            prompt_ids = out["prompt_ids"],
            response_ids = out["response_ids"][:n],
            response_mask = mask[:n],
            response_logprobs = out["response_logprobs"][:n],
            reward_score = reward,
            num_turns = traj.totals.get("turns", 0),
            metrics = AgentLoopMetrics(),
            extra_fields= {
                **gen_fields,                       # min/max_global_steps (and spec-decode stats)
                "reward": reward,                   # any env
                "jra": reward,                      # same value, the name CloudOps runs report under
                "ended_by": traj.ended_by,
                "submitted": bool(traj.final_state.get("submitted", False)),
                "infra_failure": infra_failure,
                "context_full": context_full,
            },
        )

        




