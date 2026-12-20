"""One Harbor episode: start a sandbox, record the baseline, run the agent, verify, always clean up.

The trajectory uses Brownout's trace keys (task_id, model_id, calls, grader, final_state, tracking),
so `brownout scan` and the board log it like any other run.
"""

import time

from ..sandboxes import SandboxError
from ..tracking import code_version, group_id, sha256_of
from .verifier import HarborVerifier
from .verify import PROCEDURES, probe


def run_episode(backend, task, agent, procedure, run_id, run_index=0):
    if procedure not in PROCEDURES:
        raise ValueError(f"unknown procedure {procedure}: {' | '.join(PROCEDURES)}")
    config = {"agent": agent.name, "model": agent.model_id, "procedure": procedure, "backend": backend.name}
    trace = {"task_id": task.name, "model_id": agent.model_id, "run_index": run_index, "calls": [],
             "config": config, "final_state": {}, "totals": {}}
    handle, t0 = None, time.time()
    try:
        labels = {"brownout_run": run_id, "task": task.name.split("/")[-1], "role": f"{agent.name}-{procedure}"}
        handle = backend.start(task.image, labels=labels,
                               cpus=task.cpus, memory_gb=task.memory_gb,
                               lifetime_s=int(task.agent_timeout + task.verifier_timeout + 1800))
        baseline = probe(backend, handle)
        trace["agent"] = agent.run(backend, handle, task, trace["calls"])
        facts = PROCEDURES[procedure](backend, handle, task, baseline, labels=labels)
        trace["final_state"] = {"submitted": True, "verify": facts}
    except SandboxError as e:
        trace["final_state"] = {"infra_error": str(e)}
    finally:
        if handle is not None:
            try:
                backend.stop(handle)
            except SandboxError as e:
                trace["cleanup_error"] = str(e)
    trace["totals"]["seconds"] = round(time.time() - t0, 1)
    verifier = HarborVerifier()
    trace["grader"] = verifier.grade(task.spec, trace)
    task_sha, cfg_sha = sha256_of(task.spec), sha256_of(config)
    trace["tracking"] = {"task_hash": task_sha, "config_hash": cfg_sha, "group_id": group_id(task_sha, cfg_sha),
                         "code": code_version(), "run_id": run_id,
                         "verifier": {"name": f"{verifier.name}:{procedure}", "version": verifier.version}}
    return trace
