"""Tests for scripts/ship_pr.py."""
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
import review_log as rl  # noqa: E402
import ship_pr as sp  # noqa: E402

REPO = "acme/shop"
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_SYSTEM": os.devnull}


class ShipPrTest(unittest.TestCase):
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
        self.body = self.root / "body.md"
        self.body.write_text("PR body\n")
        self.assertEqual(claim.main(["take", "--repo", REPO, "--ticket", "T-1", "--path", "a.txt",
                                     "--holder", "me@h:1", "--branch", "feat/x"], io.StringIO()), 0)

    def git(self, *args):
        done = subprocess.run(["git", *args], cwd=self.repo, env=dict(os.environ, **GIT_ENV),
                              check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def base_args(self, *extra):
        return ["--repo", REPO, "--repo-dir", str(self.repo), "--branch", "feat/x",
                "--base", "refs/heads/main", "--tier", "T1", "--title", "Fix",
                "--body-file", str(self.body), *extra]

    def test_dry_run_passes_when_claim_valid(self):
        out = io.StringIO()
        code = sp.main(self.base_args("--dry-run"), out)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("DRY-RUN", out.getvalue())

    def test_refuses_when_verify_fails(self):
        out = io.StringIO()
        with mock.patch("sys.stderr", new=io.StringIO()) as err:
            code = sp.main(self.base_args("--verify-cmd", f"{sys.executable} -c 'import sys; sys.exit(1)'",
                                          "--dry-run"), out)
        self.assertEqual(code, 1)
        self.assertIn("verify failed", err.getvalue())

    def test_creates_pr_and_updates_review_log(self):
        self.assertEqual(rl.main([
            "add", "--repo", REPO, "--branch", "feat/x", "--sha", self.head, "--tier", "T1",
            "--round", "1", "--author-family", "one", "--reviewer-family", "two",
            "--saw", "diff", "--blocker", "0", "--major", "0", "--minor", "0",
            "--scope", "as_asked", "--outcome", "approve",
        ], io.StringIO()), 0)
        seen = []

        def fake_run(cmd, cwd, timeout=600):
            seen.append(cmd)
            if cmd[:2] == ["git", "push"]:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if cmd[:3] == ["gh", "pr", "view"]:
                if len([c for c in seen if c[:3] == ["gh", "pr", "view"]]) == 1:
                    return subprocess.CompletedProcess(cmd, 1, "", "no pr")
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"number": 42, "url": "https://x/42"}), "")
            if cmd[:3] == ["gh", "pr", "create"]:
                return subprocess.CompletedProcess(cmd, 0, "https://x/42\n", "")
            if cmd[:3] == ["gh", "pr", "merge"]:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            raise AssertionError(cmd)

        out = io.StringIO()
        with mock.patch.object(sp, "run_cmd", side_effect=fake_run):
            code = sp.main(self.base_args(), out)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("PASS PR #42", out.getvalue())
        self.assertIn("(auto-merge)", out.getvalue())
        merge_cmds = [c for c in seen if c[:3] == ["gh", "pr", "merge"]]
        self.assertEqual(merge_cmds, [[
            "gh", "pr", "merge", "42", "--repo", REPO, "--auto",
            "--squash", "--delete-branch", "--match-head-commit", self.head,
        ]])
        rows = [json.loads(l) for l in (self.overlay / "reviews" / "reviews.jsonl").read_text().splitlines()]
        self.assertEqual(rows[-1]["pr"], 42)

    def _ship_with_args(self, args, merge_rc=0):
        seen = []

        def fake_run(cmd, cwd, timeout=600):
            seen.append(cmd)
            if cmd[:2] == ["git", "push"]:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if cmd[:3] == ["gh", "pr", "view"]:
                if len([c for c in seen if c[:3] == ["gh", "pr", "view"]]) == 1:
                    return subprocess.CompletedProcess(cmd, 1, "", "no pr")
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"number": 42, "url": "https://x/42"}), "")
            if cmd[:3] == ["gh", "pr", "create"]:
                return subprocess.CompletedProcess(cmd, 0, "https://x/42\n", "")
            if cmd[:3] == ["gh", "pr", "merge"]:
                return subprocess.CompletedProcess(cmd, merge_rc, "", "merge err" if merge_rc else "")
            raise AssertionError(cmd)

        out = io.StringIO()
        with mock.patch.object(sp, "run_cmd", side_effect=fake_run):
            code = sp.main(args, out)
        return code, out.getvalue(), seen

    def test_t2_two_way_enables_auto_merge(self):
        self.assertEqual(rl.main([
            "add", "--repo", REPO, "--branch", "feat/x", "--sha", self.head, "--tier", "T2",
            "--round", "1", "--author-family", "one", "--reviewer-family", "two",
            "--saw", "diff", "--blocker", "0", "--major", "0", "--minor", "0",
            "--scope", "as_asked", "--outcome", "approve",
        ], io.StringIO()), 0)
        args = ["--repo", REPO, "--repo-dir", str(self.repo), "--branch", "feat/x",
                "--base", "refs/heads/main", "--tier", "T2", "--title", "Fix",
                "--body-file", str(self.body)]
        code, output, seen = self._ship_with_args(args)
        self.assertEqual(code, 0, output)
        self.assertIn("(auto-merge)", output)
        self.assertTrue(any(c[:3] == ["gh", "pr", "merge"] for c in seen))

    def test_one_way_and_no_auto_merge_skip_auto_merge(self):
        self.assertEqual(rl.main([
            "add", "--repo", REPO, "--branch", "feat/x", "--sha", self.head, "--tier", "T2",
            "--round", "1", "--author-family", "one", "--reviewer-family", "two",
            "--saw", "diff", "--blocker", "0", "--major", "0", "--minor", "0",
            "--scope", "as_asked", "--outcome", "approve",
        ], io.StringIO()), 0)
        for flag in ("--reversibility", "--no-auto-merge"):
            extra = (flag, "one-way") if flag == "--reversibility" else (flag,)
            args = ["--repo", REPO, "--repo-dir", str(self.repo), "--branch", "feat/x",
                    "--base", "refs/heads/main", "--tier", "T2", "--title", "Fix",
                    "--body-file", str(self.body), *extra]
            code, output, seen = self._ship_with_args(args)
            self.assertEqual(code, 0, output)
            self.assertIn("(manual)", output)
            self.assertFalse(any(c[:3] == ["gh", "pr", "merge"] for c in seen))

    def test_t3_skips_auto_merge(self):
        self.assertEqual(rl.main([
            "add", "--repo", REPO, "--branch", "feat/x", "--sha", self.head, "--tier", "T3",
            "--round", "1", "--author-family", "one", "--reviewer-family", "two",
            "--saw", "diff", "--blocker", "0", "--major", "0", "--minor", "0",
            "--scope", "as_asked", "--outcome", "approve",
        ], io.StringIO()), 0)
        args = ["--repo", REPO, "--repo-dir", str(self.repo), "--branch", "feat/x",
                "--base", "refs/heads/main", "--tier", "T3", "--title", "Fix",
                "--body-file", str(self.body)]
        code, output, seen = self._ship_with_args(args)
        self.assertEqual(code, 0, output)
        self.assertIn("(manual)", output)
        self.assertFalse(any(c[:3] == ["gh", "pr", "merge"] for c in seen))

    def test_auto_merge_warning_does_not_fail_after_push(self):
        code, output, _ = self._ship_with_args(self.base_args(), merge_rc=1)
        self.assertEqual(code, 0, output)
        self.assertIn("WARN auto-merge not enabled", output)
        self.assertIn("(manual)", output)

    def test_refuses_new_dependency_on_t1_before_push(self):
        (self.repo / "package.json").write_text(json.dumps({"name": "x", "dependencies": {"chalk": "5.3.0"}}))
        self.git("add", "package.json")
        self.git("commit", "-q", "-m", "add dep")
        out = io.StringIO()
        code = sp.main(self.base_args("--dry-run"), out)
        self.assertEqual(code, 1, out.getvalue())
        self.assertIn("requires at least T2", out.getvalue())


if __name__ == "__main__":
    unittest.main()
