"""Tests for scripts/eval_golden.py."""
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import eval_golden as eg  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_SYSTEM": os.devnull}


class EvalGoldenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.overlay = self.root / "overlay"
        (self.overlay / "golden").mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": str(self.overlay)})
        env.start()
        self.addCleanup(env.stop)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True, capture_output=True, env=GIT_ENV)
        (self.repo / "acc.json").write_text(json.dumps({
            "ticket": "G-1", "items": [{"id": "A1", "criterion": "ok", "test": "t1",
                                        "state": "done", "evidence": "ok"}]}))
        (self.overlay / "golden" / "g1.json").write_text(json.dumps({
            "id": "g1",
            "repo": "acme/shop",
            "base_sha": "a" * 40,
            "ticket": "G-1",
            "tier": "T1",
            "acceptance_file": "acc.json",
            "verify_cmd": f"{sys.executable} -c 'import sys; sys.exit(0)'",
            "held_out_cmd": f"{sys.executable} -c 'import sys; sys.exit(0)'",
        }))

    def test_check_score_and_report(self):
        out = io.StringIO()
        self.assertEqual(eg.main(["check"], out), 0, out.getvalue())
        self.assertEqual(eg.main(["score", "--task", "g1", "--repo-dir", str(self.repo),
                                  "--pass-at-1", "true", "--rounds", "1"], out), 0, out.getvalue())
        r_out = io.StringIO()
        self.assertEqual(eg.main(["report", "--json"], r_out), 0)
        data = json.loads(r_out.getvalue())
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["pass_at_1_rate"], 1.0)

    def test_bad_manifest_refused(self):
        (self.overlay / "golden" / "g1.json").write_text(json.dumps({"id": "g1"}))
        with mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(eg.main(["check"]), 1)

    def test_run_step_scrubs_host_secrets_from_env(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "secret-val-123", "FOUNDRY_OVERLAY": str(self.overlay)}):
            self.assertFalse(eg.run_step(
                f"{sys.executable} -c 'import os, sys; sys.exit(0 if \"ANTHROPIC_API_KEY\" in os.environ else 1)'",
                self.repo,
            ))

    def test_run_step_supports_chained_and_commands(self):
        ok_cmd = f"{sys.executable} -c 'import sys; sys.exit(0)' && {sys.executable} -c 'import sys; sys.exit(0)'"
        fail_cmd = f"{sys.executable} -c 'import sys; sys.exit(0)' && {sys.executable} -c 'import sys; sys.exit(1)'"
        self.assertTrue(eg.run_step(ok_cmd, self.repo))
        self.assertFalse(eg.run_step(fail_cmd, self.repo))


if __name__ == "__main__":
    unittest.main()
