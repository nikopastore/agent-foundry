"""Tests for scripts/verify.py. Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts/test_verify.py

The checks run against small folders made for each test, never against this repository,
so the tests do not start the test runner again.
"""
import ast
import contextlib
import errno
import importlib.util
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("verify", REPO / "scripts" / "verify.py")
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)

GOOD = "---\nname: x\ndescription: y\n---\nbody\n"


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        for rel in ("core/FACTORY-CORE.md", "core/tiers.md"):
            self.write(rel, "text\n")
        self.write("agents/a.md", GOOD)
        self.write("skills/s/SKILL.md", GOOD)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    @contextlib.contextmanager
    def env(self, **values):
        with mock.patch.dict(os.environ, values):
            yield

    def run_verify(self, *checks):
        out = io.StringIO()
        code = verify.verify(self.root, tuple((f"c{n}", c) for n, c in enumerate(checks)), out)
        return code, out.getvalue()

    def test_frontmatter_pass(self):
        self.assertEqual(verify.check_frontmatter(self.root)[0], verify.PASS)

    def test_frontmatter_missing_block_fails(self):
        self.write("agents/b.md", "no block\n")
        state, detail, _ = verify.check_frontmatter(self.root)
        self.assertEqual(state, verify.FAIL)
        self.assertIn("agents/b.md", detail)

    def test_frontmatter_missing_description_fails(self):
        self.write("skills/t/SKILL.md", "---\nname: t\n---\n")
        state, detail, _ = verify.check_frontmatter(self.root)
        self.assertEqual(state, verify.FAIL)
        self.assertIn("description", detail)

    def test_frontmatter_no_files_blocked(self):
        (self.root / "agents/a.md").unlink()
        (self.root / "skills/s/SKILL.md").unlink()
        self.assertEqual(verify.check_frontmatter(self.root)[0], verify.BLOCKED)

    def test_frontmatter_unreadable_blocked(self):
        (self.root / "agents/a.md").write_bytes(b"\xff\xfe")
        self.assertEqual(verify.check_frontmatter(self.root)[0], verify.BLOCKED)

    def test_vendored_skill_not_checked(self):
        self.write("skills/asd-ste100/SKILL.md", "no block\n" * 500)
        self.assertEqual(verify.check_frontmatter(self.root)[0], verify.PASS)
        self.assertEqual(verify.check_sizes(self.root)[0], verify.PASS)

    def test_size_at_limit_passes(self):
        self.write("core/FACTORY-CORE.md", "x\n" * 40)
        self.assertEqual(verify.check_sizes(self.root)[0], verify.PASS)

    def test_size_over_limit_fails(self):
        self.write("core/FACTORY-CORE.md", "x\n" * 41)
        state, detail, _ = verify.check_sizes(self.root)
        self.assertEqual(state, verify.FAIL)
        self.assertIn("41 lines, the limit is 40", detail)

    def test_size_missing_core_blocked(self):
        (self.root / "core/FACTORY-CORE.md").unlink()
        self.assertEqual(verify.check_sizes(self.root)[0], verify.BLOCKED)

    def test_tests_none_found_blocked(self):
        (self.root / "scripts").mkdir()
        self.assertEqual(verify.check_tests(self.root)[0], verify.BLOCKED)

    def test_tests_failure_fails(self):
        self.write("scripts/test_x.py", "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.fail('no')\n")
        self.assertEqual(verify.check_tests(self.root)[0], verify.FAIL)

    def test_tests_skip_fails(self):
        self.write("scripts/test_x.py", "import unittest\nclass T(unittest.TestCase):\n    @unittest.skip('later')\n    def test_a(self):\n        pass\n")
        state, detail, _ = verify.check_tests(self.root)
        self.assertEqual(state, verify.FAIL)
        self.assertIn("skipped", detail)

    def test_tests_expected_failure_fails(self):
        self.write("scripts/test_x.py", "import unittest\nclass T(unittest.TestCase):\n    @unittest.expectedFailure\n    def test_a(self):\n        self.fail('no')\n")
        state, detail, _ = verify.check_tests(self.root)
        self.assertEqual(state, verify.FAIL)
        self.assertIn("expected failures", detail)

    def test_tests_unexpected_success_fails(self):
        self.write("scripts/test_x.py", "import unittest\nclass T(unittest.TestCase):\n    @unittest.expectedFailure\n    def test_a(self):\n        pass\n")
        self.assertEqual(verify.check_tests(self.root)[0], verify.FAIL)

    def test_tests_printed_verdict_on_stdout_does_not_hide_a_skip(self):
        self.write("scripts/test_x.py", "import unittest\nclass T(unittest.TestCase):\n    @unittest.skip('later')\n    def test_a(self):\n        pass\n    def test_b(self):\n        print('Ran 2 tests in 0.001s\\n\\nOK')\n")
        self.assertEqual(verify.check_tests(self.root)[0], verify.FAIL)

    def test_tests_runner_killed_is_blocked(self):
        self.write("scripts/test_x.py", "import os, unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        os._exit(0)\n")
        state, detail, _ = verify.check_tests(self.root)
        self.assertEqual(state, verify.BLOCKED)
        self.assertIn("no valid counts", detail)

    def test_tests_import_error_fails(self):
        self.write("scripts/test_x.py", "import nothing_with_this_name\n")
        self.assertEqual(verify.check_tests(self.root)[0], verify.FAIL)

    def test_tests_get_no_stdin(self):
        self.write("scripts/test_x.py", "import sys, unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(sys.stdin.read(), '')\n")
        read_end, write_end = os.pipe()  # A pipe that never closes: a test that inherits it hangs.
        saved = os.dup(0)
        os.dup2(read_end, 0)
        try:
            with self.env(VERIFY_TIMEOUT="20"):
                self.assertEqual(verify.check_tests(self.root)[0], verify.PASS)
        finally:
            os.dup2(saved, 0)
            for fd in (saved, read_end, write_end):
                os.close(fd)

    def test_command_that_cannot_start_is_blocked(self):
        code, out = verify.run(["/nonexistent/program"], self.root)
        self.assertIsNone(code)
        self.assertIn("cannot run", out)

    @unittest.skipUnless(os.path.exists("/dev/full"), "needs /dev/full")
    def test_script_with_broken_stdout_exits_two(self):
        (self.root / "scripts").mkdir()
        shutil.copy2(REPO / "scripts" / "verify.py", self.root / "scripts" / "verify.py")
        with open("/dev/full", "w") as full:
            done = subprocess.run([sys.executable, str(self.root / "scripts" / "verify.py")],
                                  stdout=full, stderr=subprocess.PIPE, text=True)
        self.assertEqual(done.returncode, 2, done.stderr)

    def test_tests_printed_text_does_not_change_result(self):
        self.write("scripts/test_x.py", "import sys, unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        print('skipped=0', file=sys.stderr)\n        print('FAILED (failures=1)', file=sys.stderr)\n")
        self.write("scripts/test_y.py", "import sys, unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        print('OK', file=sys.stderr)\n        self.fail('no')\n")
        self.assertEqual(verify.check_tests(self.root)[0], verify.FAIL)
        (self.root / "scripts/test_y.py").unlink()
        self.assertEqual(verify.check_tests(self.root)[0], verify.PASS)

    def test_check_timeout_is_blocked(self):
        self.write("scripts/test_x.py", "import time, unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        time.sleep(30)\n")
        with self.env(VERIFY_TIMEOUT="0.2"):
            state, detail, _ = verify.check_tests(self.root)
        self.assertEqual(state, verify.BLOCKED)
        self.assertIn("timed out", detail)

    def test_bad_timeout_value_is_blocked(self):
        for value in ("abc", "0", "-1", "nan"):
            with self.env(VERIFY_TIMEOUT=value):
                code, _ = self.run_verify(verify.check_tests)
            self.assertEqual(code, 2, value)

    def test_git_variables_are_removed(self):
        self.write("scripts/test_x.py", "import os, unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertNotIn('GIT_DIR', os.environ)\n")
        with self.env(GIT_DIR="/nonexistent"):
            self.assertEqual(verify.check_tests(self.root)[0], verify.PASS)

    def test_frontmatter_missing_name_fails(self):
        self.write("agents/b.md", "---\ndescription: d\n---\n")
        state, detail, _ = verify.check_frontmatter(self.root)
        self.assertEqual(state, verify.FAIL)
        self.assertIn("no 'name'", detail)

    def test_size_agent_and_skill_limits(self):
        self.write("agents/a.md", GOOD + "x\n" * 35)
        self.write("skills/s/SKILL.md", GOOD + "x\n" * 55)
        self.assertEqual(verify.check_sizes(self.root)[0], verify.PASS)
        self.write("agents/a.md", GOOD + "x\n" * 36)
        state, detail, _ = verify.check_sizes(self.root)
        self.assertEqual(state, verify.FAIL)
        self.assertIn("agents/a.md: 41 lines, the limit is 40", detail)
        self.write("agents/a.md", GOOD)
        self.write("skills/s/SKILL.md", GOOD + "x\n" * 56)
        self.assertIn("skills/s/SKILL.md: 61 lines, the limit is 60", verify.check_sizes(self.root)[1])

    def test_size_one_long_line_fails(self):
        self.write("core/tiers.md", "x" * 4799 + "\n")
        self.assertEqual(verify.check_sizes(self.root)[0], verify.PASS)
        self.write("core/tiers.md", "x" * 4800 + "\n")
        state, detail, _ = verify.check_sizes(self.root)
        self.assertEqual(state, verify.FAIL)
        self.assertIn("bytes, the limit is 4800", detail)

    def script(self):
        """Run a copy of verify.py as a program in the test folder. Return its exit code and output."""
        shutil.copy2(REPO / "scripts" / "verify.py", self.root / "scripts" / "verify.py")
        done = subprocess.run([sys.executable, str(self.root / "scripts" / "verify.py")],
                              cwd="/", capture_output=True, text=True)
        return done.returncode, done.stdout + done.stderr

    def test_script_exit_codes(self):
        self.write("scripts/test_x.py", "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n")
        self.write("scripts/ste-report.py", "print('ste-report: 2 files, 0 findings, 0 hard, 0 advisory')\n")
        code, out = self.script()
        self.assertEqual(code, 0, out)
        self.assertIn("verify: passed (4 of 4 checks passed)", out)
        self.write("agents/b.md", "no block\n")
        code, out = self.script()
        self.assertEqual(code, 1, out)
        self.assertIn("verify: FAILED (3 of 4 checks passed)", out)
        (self.root / "scripts/ste-report.py").unlink()
        code, out = self.script()
        self.assertEqual(code, 2, out)
        self.assertIn("verify: BLOCKED (2 of 4 checks passed)", out)

    def test_tests_pass(self):
        self.write("scripts/test_x.py", "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n")
        state, detail, _ = verify.check_tests(self.root)
        self.assertEqual((state, detail), (verify.PASS, "1 tests ran, 0 skipped"))

    def test_ste_missing_script_blocked(self):
        self.assertEqual(verify.check_ste(self.root)[0], verify.BLOCKED)

    def test_ste_exit_zero_without_summary_blocked(self):
        self.write("scripts/ste-report.py", "print('nothing')\n")
        self.assertEqual(verify.check_ste(self.root)[0], verify.BLOCKED)

    def test_ste_exit_one_blocked(self):
        self.write("scripts/ste-report.py", "import sys\nprint('ste-report: 1 files, 0 findings')\nsys.exit(1)\n")
        self.assertEqual(verify.check_ste(self.root)[0], verify.BLOCKED)

    def test_ste_summary_passes(self):
        self.write("scripts/ste-report.py", "print('ste-report: 2 files, 3 findings, 1 hard, 2 advisory')\n")
        state, detail, _ = verify.check_ste(self.root)
        self.assertEqual(state, verify.PASS)
        self.assertIn("2 files, 3 findings", detail)

    def test_all_pass_exit_zero(self):
        code, out = self.run_verify(lambda r: (verify.PASS, "ok", "cmd"))
        self.assertEqual(code, 0)
        self.assertIn("PASS c0: ok", out)
        self.assertIn("- c0: ok · `cmd`", out)
        self.assertIn("verify: passed (1 of 1 checks passed)", out)

    def test_fail_exit_one_and_listed_not_checked(self):
        code, out = self.run_verify(lambda r: (verify.PASS, "ok", "a"), lambda r: (verify.FAIL, "bad line", "b"))
        self.assertEqual(code, 1)
        self.assertIn("FAIL c1:\n  bad line", out)
        self.assertIn("- c1: FAIL · `b`", out.split("NOT CHECKED")[1])
        self.assertNotIn("c1", out.split("VERIFIED")[1].split("NOT CHECKED")[0])

    def test_blocked_wins_over_fail(self):
        code, _ = self.run_verify(lambda r: (verify.FAIL, "x", "a"), lambda r: (verify.BLOCKED, "y", "b"))
        self.assertEqual(code, 2)

    def test_crash_is_blocked(self):
        def crash(root):
            raise RuntimeError("boom")
        code, out = self.run_verify(crash)
        self.assertEqual(code, 2)
        self.assertIn("crashed: RuntimeError: boom", out)

    def test_unknown_state_is_blocked(self):
        code, _ = self.run_verify(lambda r: ("OK", "x", "a"))
        self.assertEqual(code, 2)

    def test_no_checks_is_blocked(self):
        code, _ = self.run_verify()
        self.assertEqual(code, 2)

    def test_failed_output_is_cut_to_tail(self):
        long = "\n".join(f"line{n}" for n in range(100))
        _, out = self.run_verify(lambda r: (verify.FAIL, long, "a"))
        self.assertIn("line99", out)
        self.assertNotIn("line10\n", out)


DEV_FULL_ID = "test_claim.OutputTest.test_check_conflict_to_full_disk_is_blocked"
PACKET_IDS = {
    DEV_FULL_ID,
    "test_claim.OutputTest.test_list_and_check_to_full_disk_are_blocked",
    "test_acceptance.AcceptanceTest.test_broken_stdout_exits_two",
    "test_verify.VerifyTest.test_script_with_broken_stdout_exits_two",
    "test_ste_report.SteReportTest.test_buffered_stdout_error_blocked",
    "test_ste_report.SteReportTest.test_cwd_dependent_symlink_blocked",
    "test_ste_report.SteReportTest.test_non_utf8_missing_name_no_traceback",
    "test_ste_report.SteReportTest.test_non_utf8_name_no_traceback",
    "test_foundry_gate.ReviewLog.test_output_that_cannot_be_written_is_exit_2",
    "test_comment_only.CheckReviewTest.test_typescript_file_goes_through_the_printer",
    "test_comment_only.CheckFailTest.test_typescript_directives_and_licence_lines_are_never_removed",
    "test_comment_only.CheckFailTest.test_typescript_printer_difference",
    "test_comment_only.CheckFailTest.test_typescript_base_parse_error_is_blocked",
    "test_comment_only.ScopeTest.test_a_reindented_base_comment_is_out_of_scope",
    "test_comment_only.BlockedTest.test_typescript_crash",
}


def facts(full=True):
    """Fact checks for a test: every fact is confirmed, except /dev/full when full is not True."""
    return dict({fact: (lambda: True) for fact in verify.FACTS}, **{verify.FULL: lambda: full})


class PlatformSkipTest(unittest.TestCase):
    """The real test runner, in a small folder, with the facts given by the test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "scripts").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def claim_test(self, skip_reason, module="test_claim", printed=""):
        (self.root / "scripts" / f"{module}.py").write_text(
            "import unittest\nclass OutputTest(unittest.TestCase):\n"
            f"    def test_other(self):\n        print({printed!r})\n"
            "    def test_check_conflict_to_full_disk_is_blocked(self):\n"
            f"        self.skipTest({skip_reason!r})\n", encoding="utf-8")

    def test_list_is_the_named_tests(self):
        self.assertIsInstance(verify.PLATFORM_SKIPS, tuple)
        self.assertEqual(len(verify.PLATFORM_SKIPS), 15)
        self.assertEqual({t for t, _, _ in verify.PLATFORM_SKIPS}, PACKET_IDS)
        self.assertEqual({f for _, _, f in verify.PLATFORM_SKIPS}, set(verify.FACTS))

    def test_listed_reason_is_the_reason_in_the_test(self):
        for test_id, want, _ in verify.PLATFORM_SKIPS:
            module, cls, method = test_id.split(".")
            tree = ast.parse((REPO / "scripts" / f"{module}.py").read_text(encoding="utf-8"))
            found = [f for c in tree.body if isinstance(c, ast.ClassDef) and c.name == cls
                     for f in c.body if isinstance(f, ast.FunctionDef) and f.name == method]
            self.assertEqual(len(found), 1, test_id)
            strings = {n.value for n in ast.walk(found[0]) if isinstance(n, ast.Constant)}
            self.assertIn(want, strings, test_id)

    def test_listed_skip_with_confirmed_fact_passes_and_is_named(self):
        self.claim_test("needs /dev/full")
        state, detail, _, notes = verify.check_tests(self.root, facts())
        self.assertEqual(state, verify.PASS, detail)
        self.assertEqual(detail, f"1 tests ran, 1 skipped by PLATFORM_SKIPS: {DEV_FULL_ID}")
        self.assertEqual(notes, (f"not run on this host: {DEV_FULL_ID} (no /dev/full)",))

    def test_listed_skip_with_fact_not_confirmed_fails(self):
        self.claim_test("needs /dev/full")
        for value in (False, None, 1, "yes"):
            with self.subTest(value=value):
                state, detail = verify.check_tests(self.root, facts(full=value))[:2]
                self.assertEqual(state, verify.FAIL)
                self.assertIn(f"cannot confirm 'no /dev/full' on this host: {DEV_FULL_ID}", detail)

    def test_fact_check_that_crashes_is_blocked(self):
        def crash():
            raise OSError("no temp folder")
        self.claim_test("needs /dev/full")
        out = io.StringIO()
        bad = dict(facts(), **{verify.FULL: crash})
        self.assertEqual(verify.verify(self.root, (("t", lambda r: verify.check_tests(r, bad)),), out), 2)

    def test_listed_id_with_wrong_reason_fails(self):
        for why in ("needs /dev/full (Linux)", "later", "", "needs /dev/full "):
            with self.subTest(why=why):
                self.claim_test(why)
                state, detail = verify.check_tests(self.root, facts())[:2]
                self.assertEqual(state, verify.FAIL)
                self.assertIn(f"not in PLATFORM_SKIPS with this reason: {DEV_FULL_ID}", detail)

    def test_unlisted_skip_fails(self):
        self.claim_test("needs /dev/full", module="test_other")
        state, detail = verify.check_tests(self.root, facts())[:2]
        self.assertEqual(state, verify.FAIL)
        self.assertIn("not in PLATFORM_SKIPS with this reason: test_other.OutputTest.", detail)

    def test_reason_comes_from_the_runner_not_from_printed_text(self):
        self.claim_test("later", printed="skipped 'needs /dev/full'")
        self.assertEqual(verify.check_tests(self.root, facts())[0], verify.FAIL)

    def test_other_outcomes_still_fail_with_a_tolerated_skip(self):
        self.claim_test("needs /dev/full")
        for body in ("self.fail('no')", "raise RuntimeError('x')"):
            with self.subTest(body=body):
                (self.root / "scripts" / "test_y.py").write_text(
                    f"import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        {body}\n")
                self.assertEqual(verify.check_tests(self.root, facts())[0], verify.FAIL)

    def test_settings_outside_the_source_do_not_widen_the_list(self):
        (self.root / "scripts" / "test_x.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.skipTest('later')\n")
        for name in ("platform_skips.txt", "PLATFORM_SKIPS", ".verify-skips", "verify.json"):
            (self.root / name).write_text("test_x.T.test_a later\n")
            (self.root / "scripts" / name).write_text("test_x.T.test_a later\n")
        values = {name: "test_x.T.test_a" for name in (
            "VERIFY_ALLOW_SKIPS", "VERIFY_PLATFORM_SKIPS", "VERIFY_SKIPS", "PLATFORM_SKIPS", "ALLOW_SKIPS")}
        with mock.patch.dict(os.environ, values):
            self.assertEqual(verify.check_tests(self.root, facts())[0], verify.FAIL)

    def test_verify_prints_tolerated_skips_under_not_checked(self):
        self.claim_test("needs /dev/full")
        out = io.StringIO()
        code = verify.verify(self.root, (("unit tests", lambda r: verify.check_tests(r, facts())),), out)
        text = out.getvalue()
        self.assertEqual(code, 0, text)
        verified, not_checked = text.split("VERIFIED")[1].split("NOT CHECKED")
        self.assertIn(f"- unit tests: 1 tests ran, 1 skipped by PLATFORM_SKIPS: {DEV_FULL_ID}", verified)
        self.assertIn(f"- unit tests: not run on this host: {DEV_FULL_ID} (no /dev/full)\n", not_checked)

    def test_check_with_bad_notes_is_blocked(self):
        out = io.StringIO()
        code = verify.verify(self.root, (("c", lambda r: (verify.PASS, "x", "cmd", (), ())),), out)
        self.assertEqual(code, 2, out.getvalue())

    def test_real_facts_match_this_host(self):
        self.assertIs(verify.FACTS[verify.FULL](), not os.path.exists("/dev/full"))
        self.assertIs(verify.FACTS[verify.PROC](), not os.path.exists("/proc/self/cwd"))
        self.assertIs(verify.FACTS[verify.NODE](), shutil.which("node") is None)
        try:
            (self.root / os.fsdecode(b"probe-\xff")).write_bytes(b"")
            refused = False
        except OSError:
            refused = True
        self.assertIs(verify.FACTS[verify.UTF8](), refused)

    def test_probe_counts_only_enoent_as_absent(self):
        for error, want in ((FileNotFoundError(errno.ENOENT, "x"), True), (PermissionError(errno.EACCES, "x"), False),
                            (OSError(errno.ELOOP, "x"), False)):
            with self.subTest(error=error):
                with mock.patch.object(verify.os, "stat", side_effect=error):
                    self.assertIs(verify.probe_absent("/probe/target"), want)
        with mock.patch.object(verify.os, "stat", return_value=os.stat("/")):
            self.assertIs(verify.probe_absent("/probe/target"), False)

    def test_utf8_fact_only_counts_the_refusal_error(self):
        real_open = os.open
        for number, want in ((errno.EILSEQ, True), (errno.EACCES, False), (errno.ENOSPC, False)):
            def refuse(path, *args, number=number, **kwargs):
                if isinstance(path, bytes) and path.endswith(b"verify-\xff"):
                    raise OSError(number, "refused")
                return real_open(path, *args, **kwargs)
            with self.subTest(number=number):
                with mock.patch.object(verify.os, "open", refuse):
                    self.assertIs(verify.refuses_non_utf8_names(), want)


# A module verify, or a Python it starts for its own logic, would import. Each writes a line when imported.
SHADOWS = ("hmac", "json", "subprocess", "re", "tempfile", "errno", "pathlib")


class ImportPathTest(unittest.TestCase):
    def test_no_file_in_scripts_runs_inside_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for rel, text in (("core/FACTORY-CORE.md", "text\n"), ("core/tiers.md", "text\n"),
                              ("agents/a.md", GOOD), ("skills/s/SKILL.md", GOOD),
                              ("scripts/test_x.py", "import unittest\nclass T(unittest.TestCase):\n"
                                                    "    def test_a(self):\n        pass\n"),
                              ("scripts/ste-report.py", "import json, re\n"
                                                        "print('ste-report: 1 files, 0 findings')\n")):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text, encoding="utf-8")
            marker = root / "imported.txt"
            for name in SHADOWS:
                (root / "scripts" / f"{name}.py").write_text(
                    f"import sys\nopen({str(marker)!r}, 'a').write('{name} ' + sys.argv[0] + '\\n')\n")
            shutil.copy2(REPO / "scripts" / "verify.py", root / "scripts" / "verify.py")
            for cwd in (root, root / "scripts"):
                with self.subTest(cwd=cwd):
                    done = subprocess.run([sys.executable, "scripts/verify.py" if cwd == root else "verify.py"],
                                          cwd=cwd, capture_output=True, text=True)
                    self.assertFalse(marker.exists(), marker.exists() and marker.read_text())
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
