"""Tests for scripts/secrets_guard.py."""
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
import secrets_guard as sg  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_SYSTEM": os.devnull}


class SecretsGuardTest(unittest.TestCase):
    def test_detects_key_without_printing_value_and_ignores_placeholders(self):
        secret = "sk" + "-ant-" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        placeholder = "sk" + "-ant-example_placeholder_key_value"
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)
            (p / "bad.py").write_text(f"k = '{secret}'\n", encoding="utf-8")
            (p / "ok.py").write_text(f"k = '{placeholder}'\n", encoding="utf-8")
            (p / ".env.example").write_text("KEY=example\n", encoding="utf-8")
            out = io.StringIO()
            code = sg.main(["scan", str(p)], out)
        self.assertEqual(code, 1)
        self.assertIn("bad.py:1 anthropic-key", out.getvalue())
        self.assertNotIn(secret, out.getvalue())
        self.assertNotIn("ok.py", out.getvalue())
        self.assertNotIn(".env.example", out.getvalue())

    def test_redacts_live_env_secrets_and_patterns(self):
        fake_env = "my_super_secret_value_9988"
        fake_gh = "ghp" + "_" + ("Z9" * 19)
        with mock.patch.dict(os.environ, {"MY_API_TOKEN": fake_env}):
            cleaned = sg.redact(f"used {fake_env} and {fake_gh}")
        self.assertNotIn(fake_env, cleaned)
        self.assertNotIn(fake_gh, cleaned)
        self.assertIn("[REDACTED]", cleaned)
        self.assertIn("[REDACTED:github-token]", cleaned)

    def test_scan_staged_and_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp)
            env = dict(os.environ, **GIT_ENV)
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True, env=env)
            (repo / "a.txt").write_text("clean\n")
            subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True, env=env)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True, env=env)
            subprocess.run(["git", "checkout", "-q", "-b", "feat/s"], cwd=repo, check=True, env=env)
            (repo / ".env").write_text("PORT=3000\n")
            subprocess.run(["git", "add", ".env"], cwd=repo, check=True, env=env)
            out = io.StringIO()
            self.assertEqual(sg.main(["scan", "--staged", "--repo", str(repo)], out), 1)
            self.assertIn(".env:0 sensitive-filename", out.getvalue())
            subprocess.run(["git", "commit", "-q", "-m", "bad"], cwd=repo, check=True, env=env)
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True,
                                  capture_output=True, text=True, env=env).stdout.strip()
            out2 = io.StringIO()
            self.assertEqual(sg.main(["scan", "--diff", "--repo", str(repo),
                                      "--base", "refs/heads/main", "--head", head], out2), 1)
            self.assertIn("sensitive-filename", out2.getvalue())

    def test_scan_tree_skips_caches_and_broken_symlinks_without_hiding_real_secrets(self):
        secret = "sk" + "-ant-" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)
            for cache_dir in (".pnpm-store", ".turbo", ".cache"):
                d = p / cache_dir
                d.mkdir()
                (d / "cached.txt").write_text(f"k = '{secret}'\n", encoding="utf-8")
            (p / "dangling").symlink_to(p / "missing-target")
            (p / "clean.txt").write_text("ok\n", encoding="utf-8")
            out = io.StringIO()
            self.assertEqual(sg.main(["scan", str(p)], out), 0)

            # Real secret placed alphabetically after dangling symlink must still be caught.
            (p / "zebra_real.py").write_text(f"k = '{secret}'\n", encoding="utf-8")
            out2 = io.StringIO()
            self.assertEqual(sg.main(["scan", str(p)], out2), 1)
            self.assertIn("zebra_real.py:1 anthropic-key", out2.getvalue())

    def test_scan_tree_still_flags_sensitive_broken_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)
            bad_link = p / ".env"
            bad_link.symlink_to(p / "missing-env")
            good_link = p / "benign-link"
            good_link.symlink_to(p / "missing-other")
            out = io.StringIO()
            self.assertEqual(sg.main(["scan", str(p)], out), 1)
            self.assertIn(".env:0 sensitive-filename", out.getvalue())

            out_direct_bad = io.StringIO()
            self.assertEqual(sg.main(["scan", str(bad_link)], out_direct_bad), 1)
            self.assertIn(".env:0 sensitive-filename", out_direct_bad.getvalue())

            out_direct_good = io.StringIO()
            self.assertEqual(sg.main(["scan", str(good_link)], out_direct_good), 0)

    def test_base_or_head_without_diff_is_refused(self):
        bad_invocations = [
            ["scan", "--base", "refs/heads/main", "--head", "a" * 40],
            ["scan", "--base", "refs/heads/main"],
            ["scan", "--head", "a" * 40],
            ["scan", "--staged", "--base", "refs/heads/main"],
            ["scan", "--base", ""],
        ]
        for argv in bad_invocations:
            with self.subTest(argv=argv):
                out = io.StringIO()
                with mock.patch("sys.stderr", new=io.StringIO()) as err:
                    code = sg.main(argv, out)
                self.assertEqual(code, 1)
                self.assertIn("REFUSED", err.getvalue())


if __name__ == "__main__":
    unittest.main()
