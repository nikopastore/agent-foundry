"""Tests for scripts/land_pr.py."""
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
import claim  # noqa: E402
import land_pr as lp  # noqa: E402
import review_log as rl  # noqa: E402

REPO = "acme/shop"
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_SYSTEM": os.devnull}


class LandPrTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.overlay = self.root / "overlay"
        (self.overlay / "reviews").mkdir(parents=True)
        (self.overlay / "state" / "claims").mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": str(self.overlay)})
        env.start()
        self.addCleanup(env.stop)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("one\n")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "init")
        self.git("checkout", "-q", "-b", "feat/x")
        (self.repo / "a.txt").write_text("two\n")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "change")
        self.head = self.git("rev-parse", "HEAD")
        self.assertEqual(rl.main([
            "add", "--repo", REPO, "--branch", "feat/x", "--sha", self.head, "--tier", "T1",
            "--round", "1", "--author-family", "one", "--reviewer-family", "two",
            "--saw", "diff", "--blocker", "0", "--major", "0", "--minor", "0",
            "--scope", "as_asked", "--outcome", "approve", "--pr", "12",
        ], io.StringIO()), 0)
        self.assertEqual(claim.main(["take", "--repo", REPO, "--ticket", "T-1", "--path", "a.txt",
                                     "--holder", "me@h:1", "--branch", "feat/x"], io.StringIO()), 0)

    def git(self, *args):
        done = subprocess.run(["git", *args], cwd=self.repo, env=dict(os.environ, **GIT_ENV),
                              check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def base_args(self, *extra):
        return ["--repo", REPO, "--repo-dir", str(self.repo), "--branch", "feat/x",
                "--base", "refs/heads/main", "--pr", "12", "--tier", "T1", *extra]

    def test_dry_run_passes_and_one_way_refuses_without_approval(self):
        out = io.StringIO()
        self.assertEqual(lp.main(self.base_args("--dry-run"), out), 0, out.getvalue())
        self.assertIn("DRY-RUN", out.getvalue())
        with mock.patch("sys.stderr", new=io.StringIO()) as err:
            code = lp.main(self.base_args("--reversibility", "one-way", "--dry-run"), io.StringIO())
        self.assertEqual(code, 1)
        self.assertIn("--owner-approved", err.getvalue())

    def test_merges_when_ci_green_and_releases_claim(self):
        def fake_run(cmd, cwd, timeout=180):
            if cmd[:3] == ["gh", "pr", "view"]:
                return subprocess.CompletedProcess(
                    cmd, 0, json.dumps({"headRefOid": self.head, "state": "OPEN", "isDraft": False}), "")
            if cmd[:3] == ["gh", "pr", "checks"]:
                return subprocess.CompletedProcess(cmd, 0, "ci\tpass\n", "")
            if cmd[:3] == ["gh", "pr", "merge"]:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            raise AssertionError(cmd)

        out = io.StringIO()
        with mock.patch.object(lp, "run_cmd", side_effect=fake_run):
            code = lp.main(self.base_args("--ticket", "T-1", "--holder", "me@h:1"), out)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("PASS merged PR #12", out.getvalue())
        self.assertEqual(list((self.overlay / "state" / "claims").glob("*.json")), [])

    def test_refuses_when_ci_fails(self):
        def fake_run(cmd, cwd, timeout=180):
            if cmd[:3] == ["gh", "pr", "view"]:
                return subprocess.CompletedProcess(
                    cmd, 0, json.dumps({"headRefOid": self.head, "state": "OPEN", "isDraft": False}), "")
            if cmd[:3] == ["gh", "pr", "checks"]:
                return subprocess.CompletedProcess(cmd, 1, "ci\tfail\n", "")
            raise AssertionError(cmd)

        with mock.patch.object(lp, "run_cmd", side_effect=fake_run), \
             mock.patch("sys.stderr", new=io.StringIO()) as err:
            code = lp.main(self.base_args(), io.StringIO())
        self.assertEqual(code, 1)
        self.assertIn("required CI checks did not pass", err.getvalue())

    def test_no_checks_reported_passes_only_when_clean(self):
        def make_fake(merge_state):
            def fake_run(cmd, cwd, timeout=180):
                if cmd[:3] == ["gh", "pr", "view"]:
                    return subprocess.CompletedProcess(
                        cmd, 0, json.dumps({
                            "headRefOid": self.head, "state": "OPEN", "isDraft": False,
                            "mergeStateStatus": merge_state,
                        }), "")
                if cmd[:3] == ["gh", "pr", "checks"]:
                    return subprocess.CompletedProcess(cmd, 1, "", "no checks reported on the 'feat/x' branch\n")
                if cmd[:3] == ["gh", "pr", "merge"]:
                    return subprocess.CompletedProcess(cmd, 0, "", "")
                raise AssertionError(cmd)
            return fake_run

        with mock.patch.object(lp, "run_cmd", side_effect=make_fake("BLOCKED")), \
             mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(lp.main(self.base_args(), io.StringIO()), 1)

        out = io.StringIO()
        with mock.patch.object(lp, "run_cmd", side_effect=make_fake("CLEAN")):
            self.assertEqual(lp.main(self.base_args(), out), 0, out.getvalue())
        self.assertIn("PASS merged PR #12", out.getvalue())


if __name__ == "__main__":
    unittest.main()
