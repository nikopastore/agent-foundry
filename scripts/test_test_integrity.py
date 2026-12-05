"""Tests for scripts/test_integrity.py."""
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_integrity as ti  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_SYSTEM": os.devnull}


class TestIntegrityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = pathlib.Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / "test_app.py").write_text("def test_one():\n    assert True\n\ndef test_two():\n    assert True\n")
        self.git("add", "test_app.py")
        self.git("commit", "-q", "-m", "init")

    def git(self, *args):
        done = subprocess.run(["git", *args], cwd=self.repo, env=dict(os.environ, **GIT_ENV),
                              check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def check(self, *extra):
        head = self.git("rev-parse", "HEAD")
        out = io.StringIO()
        code = ti.main(["check", "--repo-dir", str(self.repo), "--base", "refs/heads/main",
                        "--head", head, *extra], out)
        return code, out.getvalue()

    def test_refuses_deleted_test_file_unless_allowed(self):
        self.git("checkout", "-q", "-b", "feat/del")
        self.git("rm", "-q", "test_app.py")
        self.git("commit", "-q", "-m", "delete test")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertIn("deleted-test-file", text)
        code2, text2 = self.check("--allow-test-deletion", "dec-1")
        self.assertEqual(code2, 0, text2)

    def test_refuses_added_skip_and_decreased_test_count(self):
        self.git("checkout", "-q", "-b", "feat/skip")
        skip_marker = "@" + "unittest." + "skip('later')"
        (self.repo / "test_app.py").write_text(f"{skip_marker}\ndef test_one():\n    assert True\n")
        self.git("add", "test_app.py")
        self.git("commit", "-q", "-m", "skip and drop")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertIn("unittest-skip", text)
        self.assertIn("test-count-decreased (2 -> 1)", text)

    def test_allows_adding_tests(self):
        self.git("checkout", "-q", "-b", "feat/add")
        (self.repo / "test_app.py").write_text(
            "def test_one():\n    assert True\n\ndef test_two():\n    assert True\n\ndef test_three():\n    assert True\n"
        )
        self.git("add", "test_app.py")
        self.git("commit", "-q", "-m", "add test")
        code, text = self.check()
        self.assertEqual(code, 0, text)


if __name__ == "__main__":
    unittest.main()
