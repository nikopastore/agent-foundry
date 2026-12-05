"""Tests for scripts/ste-report.py. Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts/test_ste_report.py

Each test copies the repository's tracked files into a new git repository in a
temporary folder, changes one thing, and runs the report there.
"""
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent

# The tests' own git calls ignore the user's global and system git config (signing,
# hooks, templates) and any GIT_* variables, so the run does not depend on the machine.
GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
GIT_ENV.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


def git(cwd, *args, env=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env or GIT_ENV)


class SteReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "repo"
        listing = git(REPO, "ls-files", "-z")
        for name in filter(None, listing.stdout.split(b"\0")):
            rel = os.fsdecode(name)
            dest = self.root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, dest)
        git(self.root, "init", "-q")
        self.commit()

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self):
        git(self.root, "add", "-A")
        git(self.root, "-c", "user.name=test", "-c", "user.email=test@invalid",
            "commit", "-q", "--allow-empty", "-m", "test")

    def utf8_env(self):
        return dict(os.environ, LC_ALL="C.UTF-8", PYTHONIOENCODING="utf-8")

    def report(self, env=None):
        return subprocess.run(
            [sys.executable, str(self.root / "scripts" / "ste-report.py")],
            cwd=self.root, capture_output=True, text=True, env=env,
        )

    def assertBlocked(self, result, text):
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("BLOCKED", result.stderr)
        self.assertIn(text, result.stderr)
        self.assertTrue(result.stderr.startswith("ste-report: BLOCKED: "), result.stderr)

    def test_findings_exit_zero(self):
        (self.root / "bad.md").write_text("Use it; then go.\n")
        self.commit()
        result = self.report()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("bad.md:1:", result.stdout)
        self.assertIn("semicolon:", result.stdout)

    def test_vendored_skill_not_linted(self):
        result = self.report()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("skills/asd-ste100/", result.stdout)

    def test_missing_linter_blocked(self):
        (self.root / "skills/asd-ste100/scripts/ste-lint.py").unlink()
        self.assertBlocked(self.report(), "linter not found")

    def test_checksum_drift_blocked(self):
        with open(self.root / "skills/asd-ste100/scripts/ste-lint.py", "a") as fh:
            fh.write("\n# changed\n")
        self.assertBlocked(self.report(), "does not match VENDOR.md")

    def test_no_git_blocked(self):
        env = dict(os.environ, PATH="/nonexistent")
        self.assertBlocked(self.report(env=env), "cannot run git")

    def test_not_a_git_repo_blocked(self):
        shutil.rmtree(self.root / ".git")
        self.assertBlocked(self.report(), "git ls-files failed")

    def test_non_utf8_name_no_traceback(self):
        if sys.platform == "darwin":
            self.skipTest("macOS file systems refuse names that are not UTF-8")
        (self.root / os.fsdecode(b"bad\xff.md")).write_text("Use it; then go.\n")
        self.commit()
        for env in (None, self.utf8_env()):
            result = self.report(env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("bad\\xff.md:1:", result.stdout)
            self.assertNotIn("Traceback", result.stderr)

    def test_non_utf8_missing_name_no_traceback(self):
        if sys.platform == "darwin":
            self.skipTest("macOS file systems refuse names that are not UTF-8")
        name = self.root / os.fsdecode(b"gone\xff.md")
        name.write_text("Use it.\n")
        self.commit()
        name.unlink()
        result = self.report(env=self.utf8_env())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipped (tracked, not on disk): gone\\xff.md", result.stdout)

    def test_unlisted_vendored_file_blocked(self):
        (self.root / "skills/asd-ste100/extra.py").write_text("x = 1\n")
        self.assertBlocked(self.report(), "not listed in VENDOR.md")

    def test_removed_sum_line_blocked(self):
        vendor = self.root / "skills/asd-ste100/VENDOR.md"
        kept = [l for l in vendor.read_text().splitlines(True) if not l.endswith("  scripts/ste-lint.py\n")]
        vendor.write_text("".join(kept))
        with open(self.root / "skills/asd-ste100/scripts/ste-lint.py", "a") as fh:
            fh.write("\n# changed\n")
        self.assertBlocked(self.report(), "not listed in VENDOR.md")

    def test_buffered_stdout_error_blocked(self):
        if not os.path.exists("/dev/full"):
            self.skipTest("needs /dev/full (Linux)")
        with open("/dev/full", "w") as full:
            result = subprocess.run(
                [sys.executable, str(self.root / "scripts" / "ste-report.py")],
                cwd=self.root, stdout=full, stderr=subprocess.PIPE, text=True,
            )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertTrue(result.stderr.startswith("ste-report: BLOCKED: unexpected OSError"), result.stderr)

    def test_os_junk_in_vendored_folder_ignored(self):
        (self.root / "skills/asd-ste100/.DS_Store").write_bytes(b"\0")
        result = self.report()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_other_markdown_spellings_linted(self):
        (self.root / "NOTES.MD").write_text("Use it; then go.\n")
        (self.root / "notes.markdown").write_text("Use it; then go.\n")
        self.commit()
        result = self.report()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("NOTES.MD:1:", result.stdout)
        self.assertIn("notes.markdown:1:", result.stdout)

    def test_output_error_blocked(self):
        result = subprocess.run(
            [sys.executable, "-c",
             "import runpy, sys\n"
             "class Bad:\n"
             "    def reconfigure(self, **k): pass\n"
             "    def write(self, s): raise OSError('stdout closed')\n"
             "    def flush(self): pass\n"
             "sys.stdout = Bad()\n"
             "runpy.run_path(sys.argv[1], run_name='__main__')\n",
             str(self.root / "scripts" / "ste-report.py")],
            cwd=self.root, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertTrue(result.stderr.startswith("ste-report: BLOCKED: unexpected OSError"), result.stderr)

    def test_linter_crash_keeps_cause(self):
        (self.root / "crash.md").write_bytes(b"\xff\xfe not utf-8\n")
        self.commit()
        result = self.report()
        self.assertBlocked(result, "UnicodeDecodeError")

    def fake_linter(self, source):
        """Replace the linter with a stub and update its SHA-256 line, so only the stub's output differs."""
        lint = self.root / "skills/asd-ste100/scripts/ste-lint.py"
        lint.write_text(source)
        digest = hashlib.sha256(lint.read_bytes()).hexdigest()
        vendor = self.root / "skills/asd-ste100/VENDOR.md"
        lines = vendor.read_text().splitlines(True)
        new = [f"{digest}  scripts/ste-lint.py\n" if l.endswith("  scripts/ste-lint.py\n") else l for l in lines]
        self.assertNotEqual(lines, new)
        vendor.write_text("".join(new))

    def test_no_markdown_blocked(self):
        names = git(self.root, "ls-files", "-z", "--", "*.md").stdout.split(b"\0")
        for name in filter(None, names):
            rel = os.fsdecode(name)
            if not rel.startswith("skills/asd-ste100/"):
                git(self.root, "rm", "-q", "--", rel)
        self.commit()
        self.assertBlocked(self.report(), "no tracked Markdown files found")

    def test_linter_report_missing_field_blocked(self):
        self.fake_linter(
            "import json\n"
            "print(json.dumps({'violations': [{'file': 'x.md', 'line': 1}], 'count': 1}))\n"
        )
        self.assertBlocked(self.report(), "no valid report")

    def test_linter_report_bad_shape_blocked(self):
        for output in ("{'violations': {}, 'count': 0}",
                       "{'violations': '', 'count': 0}",
                       "{'violations': [], 'count': 5}",
                       "{'violations': []}"):
            with self.subTest(output=output):
                self.fake_linter(f"import json\nprint(json.dumps({output}))\n")
                self.assertBlocked(self.report(), "no valid report")

    def test_linter_unexpected_exit_blocked(self):
        self.fake_linter(
            "import sys\n"
            "print('{\"violations\": [], \"count\": 0}')\n"
            "sys.exit(3)\n"
        )
        result = self.report()
        self.assertBlocked(result, "linter exited 3")
        self.assertNotIn("no valid report", result.stderr)

    def test_linter_stdin_is_devnull(self):
        self.fake_linter(
            "import os, sys\n"
            "same = os.path.samestat(os.fstat(0), os.stat(os.devnull))\n"
            "print('{\"violations\": [], \"count\": 0}')\n"
            "sys.exit(0 if same else 5)\n"
        )
        result = subprocess.run(
            [sys.executable, str(self.root / "scripts" / "ste-report.py")],
            cwd=self.root, capture_output=True, text=True, stdin=subprocess.PIPE,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_git_env_ignored(self):
        (self.root / "sub").mkdir()
        (self.root / "sub/deep.md").write_text("Use it; then go.\n")
        self.commit()
        baseline = self.report()
        self.assertEqual(baseline.returncode, 0, baseline.stderr)
        summary = [l for l in baseline.stdout.splitlines() if " files, " in l]
        # An index without sub/deep.md, as git can hand to a hook.
        partial = pathlib.Path(self.tmp.name) / "partial-index"
        idx_env = dict(GIT_ENV, GIT_INDEX_FILE=str(partial))
        git(self.root, "read-tree", "HEAD", env=idx_env)
        git(self.root, "rm", "-q", "--cached", "sub/deep.md", env=idx_env)
        # Another repository with one Markdown file.
        other = pathlib.Path(self.tmp.name) / "other"
        other.mkdir()
        (other / "x.md").write_text("Go.\n")
        git(other, "init", "-q")
        git(other, "add", "x.md")
        git(other, "-c", "user.name=t", "-c", "user.email=t@invalid", "commit", "-q", "-m", "t")
        cases = {
            "GIT_GLOB_PATHSPECS": "1", "GIT_NOGLOB_PATHSPECS": "1",
            "GIT_LITERAL_PATHSPECS": "1", "GIT_ICASE_PATHSPECS": "1",
            "GIT_INDEX_FILE": str(partial), "GIT_DIR": str(other / ".git"),
        }
        for var, value in cases.items():
            with self.subTest(var=var):
                result = self.report(env=dict(os.environ, **{var: value}))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("sub/deep.md:1:", result.stdout)
                self.assertEqual([l for l in result.stdout.splitlines() if " files, " in l], summary)

    def test_symlink_in_vendored_folder_blocked(self):
        outside = pathlib.Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "evil.py").write_text("x = 1\n")
        for rel in ("extra", "scripts/extra"):
            with self.subTest(rel=rel):
                link = self.root / "skills/asd-ste100" / rel
                link.symlink_to(outside, target_is_directory=True)
                self.assertBlocked(self.report(), f"symlinks in the vendored folder: {rel}")
                link.unlink()

    def test_unreadable_vendored_folder_blocked(self):
        if os.geteuid() == 0:
            self.skipTest("root can read any folder")
        hidden = self.root / "skills/asd-ste100/hidden"
        hidden.mkdir()
        (hidden / "extra.py").write_text("x = 1\n")
        hidden.chmod(0)
        try:
            self.assertBlocked(self.report(), "cannot read vendored folder")
        finally:
            hidden.chmod(0o700)

    def test_markdown_symlink_outside_repo_blocked(self):
        outside = pathlib.Path(self.tmp.name) / "outside.md"
        outside.write_text("Go.\n")
        (self.root / "evil.md").symlink_to(outside)
        self.commit()
        self.assertBlocked(self.report(), "resolves outside the repository: evil.md")

    def test_symlinked_folder_outside_repo_blocked(self):
        outside = pathlib.Path(self.tmp.name) / "outdir"
        outside.mkdir()
        (outside / "adr.md").write_text("Use it; then go.\n")
        shutil.rmtree(self.root / "templates")
        (self.root / "templates").symlink_to(outside, target_is_directory=True)
        self.assertBlocked(self.report(), "resolves outside the repository: templates/adr.md")

    def test_blocking_fsmonitor_hook_does_not_hang(self):
        home = pathlib.Path(self.tmp.name) / "home"
        home.mkdir()
        hook = home / "hook.sh"
        hook.write_text("#!/bin/sh\nsleep 60\n")
        hook.chmod(0o755)
        (home / ".gitconfig").write_text(f"[core]\n\tfsmonitor = {hook}\n")
        env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"))
        env.pop("GIT_CONFIG_GLOBAL", None)
        result = subprocess.run(
            [sys.executable, str(self.root / "scripts" / "ste-report.py")],
            cwd=self.root, capture_output=True, text=True, env=env, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_cwd_dependent_symlink_blocked(self):
        if not os.path.isdir("/proc/self/cwd"):
            self.skipTest("needs /proc/self/cwd (Linux)")
        outside = pathlib.Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "adr.md").write_text("Use it; then go.\n")
        # The same relative target inside the repository, seen from sub/x.
        (self.root / "sub/outside").mkdir(parents=True)
        (self.root / "sub/outside/adr.md").write_text("Go.\n")
        (self.root / "sub/x").mkdir()
        (self.root / "templates/adr.md").unlink()
        (self.root / "templates/adr.md").symlink_to("/proc/self/cwd/../outside/adr.md")
        self.commit()
        result = subprocess.run(
            [sys.executable, str(self.root / "scripts" / "ste-report.py")],
            cwd=self.root / "sub/x", capture_output=True, text=True, stdin=subprocess.DEVNULL,
        )
        self.assertBlocked(result, "resolves outside the repository: templates/adr.md")

    def test_git_timeout_blocked(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("needs os.mkfifo")
        home = pathlib.Path(self.tmp.name) / "home"
        home.mkdir()
        fifo = home / "blocking-config"
        os.mkfifo(fifo)
        (home / ".gitconfig").write_text(f"[include]\n\tpath = {fifo}\n")
        env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
                   STE_REPORT_TIMEOUT="2")
        result = subprocess.run(
            [sys.executable, str(self.root / "scripts" / "ste-report.py")],
            cwd=self.root, capture_output=True, text=True, env=env,
            stdin=subprocess.DEVNULL, timeout=30,
        )
        self.assertBlocked(result, "git ls-files timed out after 2 s")

    def test_empty_timeout_uses_default(self):
        result = self.report(env=dict(os.environ, STE_REPORT_TIMEOUT=""))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_linter_timeout_blocked(self):
        self.fake_linter("import time\ntime.sleep(30)\n")
        self.assertBlocked(self.report(env=dict(os.environ, STE_REPORT_TIMEOUT="1")),
                           "linter timed out after 1 s")

    def test_bad_timeout_value_blocked(self):
        result = self.report(env=dict(os.environ, STE_REPORT_TIMEOUT="abc"))
        self.assertBlocked(result, "unexpected ValueError")
        for value in ("0", "-5", "nan"):
            with self.subTest(value=value):
                result = self.report(env=dict(os.environ, STE_REPORT_TIMEOUT=value))
                self.assertBlocked(result, "STE_REPORT_TIMEOUT must be a positive number")

    def test_markdown_symlink_inside_repo_linted(self):
        (self.root / "inner.md").write_text("Use it; then go.\n")
        (self.root / "alias.md").symlink_to("inner.md")
        self.commit()
        result = self.report()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("alias.md:1:", result.stdout)

    def test_deleted_tracked_file_skipped(self):
        (self.root / "templates/adr.md").unlink()
        result = self.report()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipped (tracked, not on disk): templates/adr.md", result.stdout)


if __name__ == "__main__":
    unittest.main()
