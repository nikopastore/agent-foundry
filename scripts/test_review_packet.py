"""Tests for scripts/review_packet.py."""
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import review_packet as rp  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_SYSTEM": os.devnull}


class ReviewPacketTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("one\n")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "init")
        self.git("checkout", "-q", "-b", "feat/x")
        (self.repo / "a.txt").write_text("one\ntwo\n")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "change")
        self.head = self.git("rev-parse", "HEAD")
        self.criteria = self.root / "criteria.md"
        self.verified = self.root / "verified.md"
        self.criteria.write_text("- A1: a.txt has two\n")
        self.verified.write_text("- verify: PASS\n")

    def git(self, *args):
        done = subprocess.run(["git", *args], cwd=self.repo, env=dict(os.environ, **GIT_ENV),
                              check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def run_rp(self, *extra):
        out = io.StringIO()
        argv = ["--repo-dir", str(self.repo), "--base", "refs/heads/main", "--head", self.head,
                "--criteria", str(self.criteria), "--verified", str(self.verified), *extra]
        with mock.patch("sys.stderr", new=io.StringIO()) as err:
            code = rp.main(argv, out)
        return code, out.getvalue(), err.getvalue()

    def test_builds_blinded_packet(self):
        out_file = self.root / "packet.md"
        code, text, err = self.run_rp("--out", str(out_file))
        self.assertEqual(code, 0, err)
        self.assertIn("wrote", text)
        body = out_file.read_text()
        self.assertIn("Blinded Review Packet", body)
        self.assertIn("A1: a.txt has two", body)
        self.assertIn("+two", body)

    def test_refuses_forbidden_author_summary_file_or_heading(self):
        bad_name = self.root / "author-summary.md"
        bad_name.write_text("my summary\n")
        out = io.StringIO()
        with mock.patch("sys.stderr", new=io.StringIO()) as err:
            code = rp.main(["--repo-dir", str(self.repo), "--base", "refs/heads/main",
                            "--head", self.head, "--criteria", str(self.criteria),
                            "--verified", str(bad_name)], out)
        self.assertEqual(code, 1, err.getvalue())
        self.verified.write_text("# Rationale\nbecause\n")
        code, _, err = self.run_rp()
        self.assertEqual(code, 1, err)

    def test_missing_file_is_blocked_and_short_sha_refused(self):
        self.criteria.unlink()
        code, _, _ = self.run_rp()
        self.assertEqual(code, 2)
        self.criteria.write_text("- A1\n")
        out = io.StringIO()
        with mock.patch("sys.stderr", new=io.StringIO()):
            code = rp.main(["--repo-dir", str(self.repo), "--base", "refs/heads/main",
                            "--head", "abc123", "--criteria", str(self.criteria),
                            "--verified", str(self.verified)], out)
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
