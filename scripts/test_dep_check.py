"""Tests for scripts/dep_check.py."""
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dep_check as dc  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_SYSTEM": os.devnull}


class DepCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = pathlib.Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / "package.json").write_text(json.dumps({"name": "x", "dependencies": {"zod": "3.24.0"}}))
        self.git("add", "package.json")
        self.git("commit", "-q", "-m", "init")

    def git(self, *args):
        done = subprocess.run(["git", *args], cwd=self.repo, env=dict(os.environ, **GIT_ENV),
                              check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def check(self, tier):
        head = self.git("rev-parse", "HEAD")
        out = io.StringIO()
        code = dc.main(["check", "--repo-dir", str(self.repo), "--base", "refs/heads/main",
                        "--head", head, "--tier", tier], out)
        return code, out.getvalue()

    def test_refuses_new_dep_on_t1_and_allows_on_t2(self):
        self.git("checkout", "-q", "-b", "feat/dep")
        (self.repo / "package.json").write_text(
            json.dumps({"name": "x", "dependencies": {"zod": "3.24.0", "chalk": "5.3.0"}})
        )
        self.git("add", "package.json")
        self.git("commit", "-q", "-m", "add chalk")
        code1, text1 = self.check("T1")
        self.assertEqual(code1, 1, text1)
        self.assertIn("requires at least T2", text1)
        code2, text2 = self.check("T2")
        self.assertEqual(code2, 0, text2)
        self.assertIn("ADDED package.json [dependencies] chalk=5.3.0", text2)

    def test_refuses_unpinned_or_url_dep_even_on_t2(self):
        self.git("checkout", "-q", "-b", "feat/baddep")
        (self.repo / "package.json").write_text(
            json.dumps({"name": "x", "dependencies": {"zod": "3.24.0", "evil": "latest"}})
        )
        self.git("add", "package.json")
        self.git("commit", "-q", "-m", "add latest")
        code, text = self.check("T2")
        self.assertEqual(code, 1, text)
        self.assertIn("BAD SPEC", text)

    def test_script_only_package_json_edit_passes_on_t1(self):
        self.git("checkout", "-q", "-b", "feat/script")
        (self.repo / "package.json").write_text(
            json.dumps({"name": "x", "scripts": {"lint": "eslint ."}, "dependencies": {"zod": "3.24.0"}})
        )
        self.git("add", "package.json")
        self.git("commit", "-q", "-m", "add script")
        code, text = self.check("T1")
        self.assertEqual(code, 0, text)


if __name__ == "__main__":
    unittest.main()
