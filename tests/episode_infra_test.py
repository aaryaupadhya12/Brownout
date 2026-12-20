"""episode-loop 1.1.0: infra failures. A failed reset() is an env error (not a crash), close() always
runs, and src/report.py counts an episode ended by an env / model / harness error as an infra failure,
never averaged in as 0 (train/verl_bridge leaves it out of the gradient). grader.ok keeps its meaning:
the scorer ran (tests/trace_test.py, frozen). --resume re-runs env failures as it re-runs API failures."""

import json
import os
import socket
import sys
import tempfile
import unittest
from dataclasses import asdict

from src.fake_model import FakeModel, call, scripted
from src.harness import run_episode
from src.interface_v1 import Task
from src.mcp_core import BrownoutMCP
from src.mcp_env import McpEnv
from src.report import infra_failed
from src.scoring import Verifier, reward
from src.store import is_done

TASK = Task("t1", 0, {"prompt": "go"})


class OneReward(Verifier):
    name, version, needs_env = "one", "0.1.0", False

    @reward()
    def always(self, task, trace):
        return 1.0


class StubEnv:
    system_prompt = "sys"

    def __init__(self, fail_reset=False, fail_step=False, fail_close=False):
        self.fail_reset, self.fail_step, self.fail_close = fail_reset, fail_step, fail_close
        self.closed = 0
        self._done = False

    def tool_schema(self):
        return [{"type": "function", "function": {"name": "submit", "description": "",
                                                  "parameters": {"type": "object", "properties": {}}}}]

    def reset(self, task):
        if self.fail_reset:
            raise ConnectionError("tool server unreachable")
        return "go"

    def step(self, tool, args):
        if self.fail_step:
            raise ConnectionError("tool server died")
        self._done = True
        return {"output": "ok"}

    def snapshot(self):
        return {"submitted": self._done}

    def close(self):
        self.closed += 1
        if self.fail_close:
            raise OSError("port already gone")

    @property
    def done(self):
        return self._done


class BrokenScorer(Verifier):
    name, version, needs_env = "broken", "0.1.0", False

    @reward()
    def explodes(self, task, trace):
        raise ValueError("bug in the scorer")


def infra(traj):
    return infra_failed(asdict(traj))


class RaisingModel:
    model_id = "raising"

    def __init__(self, exc):
        self.exc = exc

    def complete(self, messages, tools, temperature=0.0):
        raise self.exc


def submit_once():
    return FakeModel([scripted(call("c1", "submit", {}))])


def run(env, model=None):
    return run_episode(env, TASK, model or submit_once(), max_turns=3, verifier=OneReward())


class TestInfraFailures(unittest.TestCase):
    def test_clean_episode_is_ok_and_closed_once(self):
        env = StubEnv()
        traj = run(env)
        self.assertEqual((traj.ended_by, traj.grader.ok, traj.grader.reward, env.closed), ("submit", True, 1.0, 1))
        self.assertFalse(infra(traj))

    def test_failed_reset_is_an_env_error_not_a_crash(self):
        env = StubEnv(fail_reset=True)
        traj = run(env)
        self.assertEqual(traj.ended_by, "error")
        self.assertEqual([(e.where, e.type) for e in traj.errors], [("env", "ConnectionError")])
        self.assertTrue(infra(traj))                    # kept out of the report's means
        self.assertTrue(traj.grader.ok)                 # the scorer itself ran
        self.assertEqual(env.closed, 1)
        self.assertEqual([m["kind"] for m in traj.messages], ["system"])     # no task prompt was produced

    def test_env_crash_mid_episode(self):
        env = StubEnv(fail_step=True)
        traj = run(env)
        self.assertEqual((traj.ended_by, infra(traj), env.closed), ("error", True, 1))

    def test_model_api_failure_is_not_ok(self):
        traj = run(StubEnv(), RaisingModel(TimeoutError("API down")))
        self.assertEqual([(e.where, e.type) for e in traj.errors], [("model", "TimeoutError")])
        self.assertTrue(infra(traj))

    def test_scorer_crash_is_grader_not_ok_and_not_infra(self):
        traj = run_episode(StubEnv(), TASK, submit_once(), max_turns=3, verifier=BrokenScorer())
        self.assertFalse(traj.grader.ok)
        self.assertFalse(infra(traj))

    def test_failing_close_is_recorded_not_raised(self):
        env = StubEnv(fail_close=True)
        traj = run(env)
        self.assertEqual(env.closed, 1)
        self.assertIn(("env", "OSError"), [(e.where, e.type) for e in traj.errors])

    def test_resume_reruns_env_failures(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "ep.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"ended_by": "error", "errors": [{"where": "env", "type": "McpTransportError"}]}, f)
            self.assertFalse(is_done(path))


def dead_url():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}/mcp"


def make_mcp(task):
    mcp = BrownoutMCP("t")

    @mcp.tool(is_terminal=True)
    def submit():
        "Finish."
        return "done"

    return mcp


class TestMcpEnvReset(unittest.TestCase):
    def test_unreachable_http_server(self):
        env = McpEnv(make_mcp, transport="http", url=dead_url(), timeout=5)
        traj = run(env)
        self.assertEqual([(e.where, e.type) for e in traj.errors], [("env", "McpTransportError")])
        self.assertTrue(infra(traj))
        self.assertIsNone(env._client)

    def test_stdio_server_that_exits_leaves_no_process(self):
        env = McpEnv(make_mcp, transport="stdio", command=[sys.executable, "-c", "pass"], timeout=10)
        with self.assertRaises(Exception):
            env.reset(TASK)
        self.assertIsNone(env._client)
        traj = run(McpEnv(make_mcp, transport="stdio", command=[sys.executable, "-c", "pass"], timeout=10))
        self.assertEqual((traj.ended_by, infra(traj)), ("error", True))


if __name__ == "__main__":
    unittest.main()
