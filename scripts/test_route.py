import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import route


class Routing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name) / "routing.json"
        self.pins = dict(sol="gpt-sol", astra="gpt-astra", opus="claude-opus", gemini="gemini-pro",
                         mechanical="local:q8", experiment="test-model", domain="specialist")
        self.config.write_text(json.dumps(self.pins))
        env = patch.dict(os.environ, FOUNDRY_OVERLAY=tmp.name)
        env.start()
        self.addCleanup(env.stop)

    def plan(self, *args, code=0):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(route.main(list(args)), code, output.getvalue())
        return json.loads(output.getvalue())

    def test_routes(self):
        for tier, kind, runner, effort in [
            ("T1", "routine", "hermes", "low"), ("T2", "routine", "codex", "low"),
            ("T1", "precision", "codex", "low"), ("T2", "architecture", "codex", "high"),
            ("T2", "debug", "codex", "high"), ("T1", "coordination", "hermes", "high"),
            ("T0", "mechanical", "local", None), ("T1", "experiment", "local", None),
            ("T1", "domain", "local", None)]:
            r = self.plan(tier, kind)
            self.assertEqual((r["worker"]["runner"], r["effort"]), (runner, effort))
        for args in [("T3", "routine"), ("T1", "precision", "--one-way"),
                     ("T2", "domain"), ("T1", "mechanical")]:
            self.assertNotIn("worker", self.plan(*args, code=1))

    def test_limits(self):
        for i, effort in enumerate(("low", "high", "xhigh")):
            r = self.plan("T1", "routine", "--local-failures", str(i))
            self.assertEqual(r["effort"], effort)
            if i:
                self.assertEqual(r["worker"]["model"], "gpt-astra")
        self.assertEqual(self.plan("T2", "architecture", "--ci-failures", "1")["effort"], "xhigh")
        self.assertEqual(self.plan("T1", "routine", "--prior-effort", "high")["effort"], "high")
        for args in [("--local-failures", "3"), ("--ci-failures", "2"), ("--blocked",)]:
            self.assertNotIn("worker", self.plan("T1", "routine", *args, code=2))

    def test_retry(self):
        prev = self.config.parent / "previous.json"
        r = self.plan("T1", "routine")
        args = ["T1", "routine", "--previous", str(prev), "--result"]
        for count, effort in [(1, "high"), (2, "xhigh")]:
            prev.write_text(json.dumps(r))
            r = self.plan(*args, "local-fail")
            self.assertEqual((r["local_failures"], r["effort"]), (count, effort))
        prev.write_text(json.dumps(r))
        for outcome in ["local-fail", "blocked"]:
            self.assertNotIn("worker", self.plan(*args, outcome, code=2))
        self.assertNotIn("worker", self.plan("T0", *args[1:], "ci-fail", code=2))
        prev.write_text(json.dumps(self.plan("T2", "debug")))
        self.assertEqual(self.plan("T2", "debug", *args[2:], "ci-fail")["effort"], "xhigh")

    def test_local_stays_local(self):
        for args in [("T0", "mechanical", "--local-failures", "1"),
                     ("T1", "domain", "--prior-effort", "high")]:
            self.assertNotIn("worker", self.plan(*args, code=1))
        prev = self.config.parent / "previous.json"
        prev.write_text(json.dumps(self.plan("T1", "experiment")))
        self.assertNotIn("worker", self.plan("T1", "experiment", "--previous", str(prev),
                                             "--result", "local-fail", code=1))

    def test_review(self):
        for kind in ["routine", "precision", "architecture", "coordination", "experiment"]:
            r = self.plan("T1", kind)
            self.assertNotEqual(r["worker"]["family"], r["reviewer"]["family"])
        self.assertEqual(self.plan("T1", "routine", "--reviewer", "gemini")["reviewer"]["runner"], "agy")
        self.pins["mechanical"] = "gemma4:local"
        self.config.write_text(json.dumps(self.pins))
        self.assertNotIn("worker", self.plan("T0", "mechanical", "--reviewer", "gemini", code=2))
        del self.pins["opus"]
        self.config.write_text(json.dumps(self.pins))
        self.assertNotIn("worker", self.plan("T1", "routine", code=2))

    def test_argv(self):
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected launch")):
            self.assertEqual(self.plan("T1", "routine")["worker"]["argv"],
                             ["hermes", "--model", "gpt-sol", "--reasoning", "low"])
            self.assertIn('model_reasoning_effort="low"', self.plan("T1", "precision")["worker"]["argv"])
            r = self.plan("T1", "precision")
            self.assertEqual(r["worker"]["argv"], ["codex", "exec", "--model", "gpt-astra",
                                                    "-c", 'model_reasoning_effort="low"'])
            self.assertEqual(r["reviewer"]["argv"], ["claude", "--model", "claude-opus", "--effort", "high"])
            g = self.plan("T1", "precision", "--reviewer", "gemini")
            self.assertEqual(g["reviewer"]["argv"], ["agy", "--model", "gemini-pro"])
        self.assertEqual(self.plan("T1", "unknown", code=2)["status"], "stop")
        for bad in ["{", "[]", '{"sol":"--bad"}', '{"sol":"claude-opus","opus":"claude-x"}']:
            self.config.write_text(bad)
            self.assertNotIn("worker", self.plan("T1", "routine", code=2))
        self.config.unlink()
        self.assertNotIn("worker", self.plan("T1", "routine", code=2))
