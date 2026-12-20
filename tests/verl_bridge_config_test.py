"""verl bridge de-hardcoding (mcp-core): agent_loop settings, env name, infra-failure rule, and the
Modal app's defaults. verl is not installed here, so agent_loop is imported against stand-in
modules; modal_app is checked only if modal is installed."""

import importlib
import os
import sys
import types
import unittest
import warnings
from types import SimpleNamespace
from unittest import mock

from src.contracts import ErrorRecord


def verl_stubs():
    """The names agent_loop imports from verl, as stand-ins."""
    mods = {n: types.ModuleType(n) for n in ("verl", "verl.experimental", "verl.experimental.agent_loop",
                                            "verl.experimental.agent_loop.agent_loop",
                                            "verl.experimental.agent_loop.tool_parser")}
    al = mods["verl.experimental.agent_loop.agent_loop"]
    al.AgentLoopBase = object
    al.AgentLoopMetrics = lambda **kw: SimpleNamespace(**kw)
    al.AgentLoopOutput = lambda **kw: SimpleNamespace(**kw)
    al.register = lambda name: (lambda cls: cls)
    mods["verl.experimental.agent_loop.tool_parser"].ToolParser = object
    return mods


def import_agent_loop():
    with mock.patch.dict(sys.modules, verl_stubs()):
        sys.modules.pop("train.verl_bridge.agent_loop", None)
        module = importlib.import_module("train.verl_bridge.agent_loop")
    sys.modules.pop("train.verl_bridge.agent_loop", None)     # don't leave a stub-built module behind
    return module


def traj(ok=True, errors=(), reward=1.0):
    return SimpleNamespace(grader=SimpleNamespace(ok=ok, reward=reward), errors=list(errors),
                           totals={"turns": 2}, ended_by="submit", final_state={"submitted": True})


class TestAgentLoopSettings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.al = import_agent_loop()

    def test_defaults_are_the_old_values(self):
        self.assertEqual(self.al.settings({}), {"env": None, "tool_parser": "qwen3_coder", "max_turns": 20,
                                               "tokens_per_turn": 4096, "model_id": "policy", "save_dir": None})

    def test_environment_overrides(self):
        k = self.al.settings({"BROWNOUT_ENV": "./pilots/inoculation", "BROWNOUT_MAX_TURNS": "6",
                              "BROWNOUT_TOOL_PARSER": "hermes"})
        self.assertEqual((k["env"], k["max_turns"], k["tool_parser"]), ("./pilots/inoculation", 6, "hermes"))

    def test_env_name_row_first_then_knob(self):
        knobs = self.al.settings({"BROWNOUT_ENV": "./pilots/x"})
        self.assertEqual(self.al.env_name({"env": "cloudops-boutique"}, knobs), "cloudops-boutique")
        self.assertEqual(self.al.env_name({}, knobs), "./pilots/x")
        with self.assertRaises(KeyError):
            self.al.env_name({}, self.al.settings({}))

    def test_infra_failure(self):
        f = self.al.is_infra_failure
        self.assertFalse(f(traj()))
        self.assertTrue(f(traj(ok=False)))
        self.assertTrue(f(traj(errors=[ErrorRecord("model", "TimeoutError", "")])))
        self.assertFalse(f(traj(errors=[ErrorRecord("model", "ContextFull", "")])))   # the policy's doing
        self.assertTrue(f(traj(errors=[ErrorRecord("env", "McpTransportError", "server exited")])))

    def test_output_reports_reward_and_jra_and_masks_infra(self):
        model = SimpleNamespace(output=lambda: {"prompt_ids": [1], "response_ids": [2, 3], "response_mask": [1, 0],
                                                "response_logprobs": [-0.5, 0.0]})
        out = self.al.BrownoutAgentLoop.to_output(None, model, traj(reward=0.75), 8, {})
        self.assertEqual((out.extra_fields["reward"], out.extra_fields["jra"], out.reward_score), (0.75, 0.75, 0.75))
        broken = traj(errors=[ErrorRecord("env", "McpTransportError", "")], reward=1.0)
        out = self.al.BrownoutAgentLoop.to_output(None, model, broken, 8, {})
        self.assertEqual((out.reward_score, out.response_mask, out.extra_fields["infra_failure"]), (0.0, [0, 0], True))


def have_modal():
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import modal  # noqa: F401
        return True
    except ImportError:
        return False


@unittest.skipUnless(have_modal(), "modal is not installed")
class TestModalApp(unittest.TestCase):
    KEYS = ("BROWNOUT_MODEL", "BROWNOUT_GPU", "BROWNOUT_ENV", "BROWNOUT_SPLIT_FILE", "BROWNOUT_EXCLUDE_TRAIN",
            "BROWNOUT_MODEL_REVISION")

    def load(self, **env):
        clean = {k: v for k, v in os.environ.items() if k not in self.KEYS}
        with mock.patch.dict(os.environ, {**clean, **env}, clear=True), warnings.catch_warnings():
            warnings.simplefilter("ignore")
            sys.modules.pop("train.verl_bridge.modal_app", None)
            module = importlib.import_module("train.verl_bridge.modal_app")
        sys.modules.pop("train.verl_bridge.modal_app", None)
        return module

    def test_defaults_are_the_cloudops_pilot(self):
        m = self.load()
        self.assertEqual((m.MODEL, m.GPU, m.ENV_TARGET, m.SPLIT_FILE, m.MODEL_REVISION),
                         ("Qwen/Qwen3-4B", "H100", "cloudops-boutique", "splits/cloudops-boutique.json", None))
        self.assertEqual(m.EXCLUDE_TRAIN, "boutique-admission,boutique-codedefect,boutique-performance")
        self.assertIn("git clone https://github.com/LLM4Ops/Cloud-OpsBench /opt/cloudopsbench", m.image_commands(m.CLOUDOPS))
        self.assertEqual(m.env_vars(), {"BROWNOUT_ENV": "cloudops-boutique", "CLOUDOPSBENCH_ROOT": "/opt/cloudopsbench"})

    def test_folder_env_needs_no_cloudops(self):
        m = self.load(BROWNOUT_ENV="./pilots/inoculation", BROWNOUT_MODEL="Qwen/Qwen3-8B", BROWNOUT_GPU="H200",
                      BROWNOUT_MODEL_REVISION="abc123")
        self.assertEqual((m.MODEL, m.GPU, m.NAME, m.ENV_TAG, m.EXCLUDE_TRAIN, m.SPLIT_FILE),
                         ("Qwen/Qwen3-8B", "H200", "qwen3-8b", "inoculation", "", None))
        self.assertFalse(any("Cloud-OpsBench" in c for c in m.image_commands(m.CLOUDOPS)))
        self.assertEqual(m.env_vars(), {"BROWNOUT_ENV": "./pilots/inoculation"})
        self.assertEqual(m.settings_in_image()["BROWNOUT_MODEL_REVISION"], "abc123")


if __name__ == "__main__":
    unittest.main()
