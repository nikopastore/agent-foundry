"""Tests for scripts/sample_commits.py."""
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
import sample_commits as sc  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_SYSTEM": os.devnull}


class SampleCommitsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = pathlib.Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *args, extra_env=None):
        env = dict(os.environ, **GIT_ENV)
        if extra_env:
            env.update(extra_env)
        done = subprocess.run(["git", *args], cwd=self.repo, env=env, check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def test_samples_largest_plus_deterministic_random_commits(self):
        for n in range(1, 7):
            fn = self.repo / f"f{n}.txt"
            lines = "\n".join(f"line {i}" for i in range(40 if n == 3 else 2)) + "\n"
            fn.write_text(lines, encoding="utf-8")
            self.git("add", fn.name)
            self.git("commit", "-q", "-m", f"commit {n}")

        out1 = io.StringIO()
        out2 = io.StringIO()
        args = ["--repo-dir", str(self.repo), "--base", "refs/heads/main", "--days", "7",
                "--count", "3", "--seed", "42", "--json"]
        self.assertEqual(sc.main(args, out1), 0, out1.getvalue())
        self.assertEqual(sc.main(args, out2), 0, out2.getvalue())
        d1 = json.loads(out1.getvalue())
        d2 = json.loads(out2.getvalue())
        self.assertEqual(d1, d2)
        self.assertEqual(d1["total_in_window"], 6)
        self.assertEqual(d1["sampled"], 3)
        self.assertEqual(d1["commits"][0]["subject"], "commit 3")
        self.assertEqual(d1["commits"][0]["reason"], "largest")
        self.assertEqual([c["reason"] for c in d1["commits"][1:]], ["random", "random"])

    def test_returns_all_when_count_exceeds_window_and_handles_empty_window(self):
        (self.repo / "a.txt").write_text("hi\n", encoding="utf-8")
        self.git("add", "a.txt")
        old_env = {"GIT_AUTHOR_DATE": "2020-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z"}
        self.git("commit", "-q", "-m", "old commit", extra_env=old_env)

        out = io.StringIO()
        self.assertEqual(sc.main(["--repo-dir", str(self.repo), "--days", "7", "--json"], out), 0)
        self.assertEqual(json.loads(out.getvalue())["total_in_window"], 0)

        (self.repo / "b.txt").write_text("new\n", encoding="utf-8")
        self.git("add", "b.txt")
        self.git("commit", "-q", "-m", "fresh commit")
        out2 = io.StringIO()
        self.assertEqual(sc.main(["--repo-dir", str(self.repo), "--days", "7", "--count", "5", "--json"], out2), 0)
        d2 = json.loads(out2.getvalue())
        self.assertEqual(d2["sampled"], 1)
        self.assertEqual(d2["commits"][0]["reason"], "all")

    def test_refuses_bad_args_and_blocks_missing_repo_or_ref(self):
        with mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(sc.main(["--repo-dir", str(self.repo), "--days", "0"]), 1)
            self.assertEqual(sc.main(["--repo-dir", str(self.repo), "--count", "0"]), 1)
            self.assertEqual(sc.main(["--repo-dir", str(self.repo), "--base", "refs/heads/nope"]), 2)
            self.assertEqual(sc.main(["--repo-dir", str(self.repo / "missing")]), 2)


if __name__ == "__main__":
    unittest.main()
