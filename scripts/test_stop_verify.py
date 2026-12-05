"""Tests for hooks/stop-verify.py. Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts/test_stop_verify.py

Each test makes a git repository with its own scripts/verify.py and its own state folder.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HOOK = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "stop-verify.py"
GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
GIT_ENV.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


class StopVerifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "repo"
        self.state = pathlib.Path(self.tmp.name) / "state"
        (self.root / "scripts").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True, capture_output=True, env=GIT_ENV)
        self.set_verify(0)

    def tearDown(self):
        self.tmp.cleanup()

    def set_verify(self, code):
        (self.root / "scripts" / "verify.py").write_text(f"import sys\nprint('verify output {code}')\nsys.exit({code})\n")

    def hook(self, stdin=None, session="s1", cwd=None):
        if stdin is None:
            stdin = json.dumps({"session_id": session, "cwd": str(cwd or self.root)})
        env = dict(GIT_ENV, XDG_STATE_HOME=str(self.state), **getattr(self, "extra", {}))
        return subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True, env=env)

    def test_pass_allows(self):
        result = self.hook()
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_fail_blocks_with_output(self):
        self.set_verify(1)
        result = self.hook()
        self.assertEqual(result.returncode, 2)
        self.assertIn("verify output 1", result.stderr)
        self.assertIn("round 1 of 3", result.stderr)

    def test_blocked_verify_blocks(self):
        self.set_verify(2)
        self.assertEqual(self.hook().returncode, 2)

    def test_round_cap_then_allow(self):
        self.set_verify(1)
        for n in (1, 2, 3):
            self.assertIn(f"round {n} of 3", self.hook().stderr)
        last = self.hook()
        self.assertEqual(last.returncode, 2)
        self.assertIn("Report to the owner", last.stderr)
        self.assertEqual(self.hook().returncode, 0)
        self.assertIn("round 1 of 3", self.hook().stderr)

    def test_pass_resets_count(self):
        self.set_verify(1)
        self.hook()
        self.hook()
        self.set_verify(0)
        self.assertEqual(self.hook().returncode, 0)
        self.set_verify(1)
        self.assertIn("round 1 of 3", self.hook().stderr)

    def test_sessions_count_apart(self):
        self.set_verify(1)
        self.hook(session="a")
        self.assertIn("round 1 of 3", self.hook(session="b").stderr)

    def test_subfolder_finds_repository(self):
        self.set_verify(1)
        sub = self.root / "a" / "b"
        sub.mkdir(parents=True)
        self.assertEqual(self.hook(cwd=sub).returncode, 2)

    def test_no_verify_command_allows(self):
        (self.root / "scripts" / "verify.py").unlink()
        self.assertEqual(self.hook().returncode, 0)

    def test_not_a_repository_allows(self):
        with tempfile.TemporaryDirectory() as plain:
            self.assertEqual(self.hook(cwd=plain).returncode, 0)

    def test_bad_json_blocks(self):
        result = self.hook(stdin="not json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("stop-verify: BLOCKED", result.stderr)

    def test_missing_cwd_blocks(self):
        self.assertEqual(self.hook(stdin=json.dumps({"session_id": "s1"})).returncode, 2)

    def test_session_id_with_path_blocks(self):
        self.set_verify(1)
        self.assertEqual(self.hook(session="../x").returncode, 2)
        self.assertFalse(self.state.exists())

    def counter(self, text):
        path = self.state / "agent-foundry" / "stop-verify" / "s1"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def assertBounded(self, **kwargs):
        """Five failed stops in a row: four block, the fifth lets the turn end."""
        codes = [self.hook(**kwargs).returncode for _ in range(5)]
        self.assertEqual(codes, [2, 2, 2, 2, 0])

    def test_counter_not_a_number_starts_at_zero(self):
        for text in ("not a number", "", "-5"):
            self.counter(text)
            self.set_verify(1)
            self.assertIn("round 1 of 3", self.hook().stderr)
            self.set_verify(0)
            self.assertEqual(self.hook().returncode, 0)

    def test_large_counter_still_runs_verify(self):
        self.counter("9")
        self.assertEqual(self.hook().returncode, 0)
        self.assertFalse((self.state / "agent-foundry" / "stop-verify" / "s1").exists())

    def test_fail_rounds_are_bounded(self):
        self.set_verify(1)
        self.assertBounded()

    def test_timeout_is_a_bounded_failed_round(self):
        (self.root / "scripts" / "verify.py").write_text("import time\ntime.sleep(30)\n")
        self.extra = {"STOP_VERIFY_TIMEOUT": "0.2"}
        first = self.hook()
        self.assertEqual(first.returncode, 2)
        self.assertIn("timed out", first.stderr)
        self.assertIn("round 1 of 3", first.stderr)

    def test_bad_timeout_value_is_a_failed_round(self):
        self.extra = {"STOP_VERIFY_TIMEOUT": "abc"}
        self.assertBounded()

    def test_cwd_inside_git_folder_blocks(self):
        self.set_verify(1)
        result = self.hook(cwd=self.root / ".git")
        self.assertEqual(result.returncode, 2)
        self.assertIn("git could not name the repository", result.stderr)

    def test_broken_git_config_blocks_and_is_bounded(self):
        with open(self.root / ".git" / "config", "a") as handle:
            handle.write("[broken\n")
        self.assertBounded()

    def test_state_folder_not_writable_blocks_every_time(self):
        self.set_verify(1)
        self.state.write_text("a file where the state folder must be")
        self.assertEqual([self.hook().returncode for _ in range(6)], [2] * 6)

    def test_cwd_not_a_folder_blocks(self):
        result = self.hook(cwd=self.root / "missing")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cwd is missing or is not a folder", result.stderr)

    def test_session_id_not_text_blocks(self):
        stdin = json.dumps({"session_id": ["s1"], "cwd": str(self.root)})
        self.assertEqual(self.hook(stdin=stdin).returncode, 2)

    def test_output_is_cut_to_tail(self):
        (self.root / "scripts" / "verify.py").write_text(
            "import sys\nfor n in range(200):\n    print(f'line{n}.')\nsys.exit(1)\n")
        err = self.hook().stderr
        self.assertIn("line199.", err)
        self.assertIn("line140.", err)
        self.assertNotIn("line139.", err)

    def test_git_variables_do_not_move_the_repository(self):
        self.set_verify(1)
        with tempfile.TemporaryDirectory() as other:
            subprocess.run(["git", "init", "-q"], cwd=other, check=True, capture_output=True, env=GIT_ENV)
            self.extra = {"GIT_DIR": os.path.join(other, ".git"), "GIT_WORK_TREE": other}
            self.assertEqual(self.hook().returncode, 2)


class GitHookTest(unittest.TestCase):
    """hooks/git/pre-commit run the way git runs it: from inside the repository."""

    def run_hook(self, code, sub=""):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "scripts").mkdir()
            (root / "scripts" / "verify.py").write_text(f"import sys\nprint('ran')\nsys.exit({code})\n")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True, env=GIT_ENV)
            (root / "sub").mkdir()
            return subprocess.run(["sh", str(HOOK.parent / "git" / "pre-commit")], cwd=root / sub,
                                  capture_output=True, text=True, env=GIT_ENV)

    def test_pass_exits_zero(self):
        result = self.run_hook(0)
        self.assertEqual((result.returncode, result.stdout), (0, "ran\n"))

    def test_fail_and_blocked_stop_git(self):
        self.assertEqual(self.run_hook(1).returncode, 1)
        self.assertEqual(self.run_hook(2, sub="sub").returncode, 2)

    def test_outside_a_repository_stops(self):
        with tempfile.TemporaryDirectory() as plain:
            result = subprocess.run(["sh", str(HOOK.parent / "git" / "pre-commit")], cwd=plain,
                                    capture_output=True, text=True, env=GIT_ENV)
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
