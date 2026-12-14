"""Tests for scripts/review_log.py and scripts/foundry_gate.py.
Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts/test_foundry_gate.py"""
import datetime
import hashlib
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
import foundry_gate as fg  # noqa: E402
import review_log as rl  # noqa: E402

REPO = "acme/shop"
A = "a" * 40
B = "b" * 40
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_SYSTEM": os.devnull}


def add_args(sha=A, outcome="approve", **over):
    args = {"--repo": REPO, "--branch": "feat/x", "--sha": sha, "--tier": "T2", "--round": "1",
            "--author-family": "one", "--reviewer-family": "two", "--saw": "diff",
            "--blocker": "0", "--major": "0", "--minor": "1", "--scope": "as_asked",
            "--outcome": outcome}
    args.update(over)
    flat = ["add"]
    for key, value in args.items():
        if value is not None:
            flat += [key, value]
    return flat


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.overlay = pathlib.Path(self.tmp.name) / "overlay"
        (self.overlay / "reviews").mkdir(parents=True)
        (self.overlay / "state" / "claims").mkdir(parents=True)
        self.log = self.overlay / "reviews" / "reviews.jsonl"
        env = mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": str(self.overlay)})
        env.start()
        self.addCleanup(env.stop)

    def log_cmd(self, argv):
        out = io.StringIO()
        with mock.patch("sys.stderr", new=io.StringIO()) as err:
            code = rl.main(argv, out)
        return code, out.getvalue() + err.getvalue()

    def gate(self, argv):
        out = io.StringIO()
        with mock.patch("sys.stderr", new=io.StringIO()) as err:
            code = fg.main(argv, out)
        return code, out.getvalue() + err.getvalue()

    def lines(self):
        return [json.loads(l) for l in self.log.read_text().splitlines()] if self.log.exists() else []


class ReviewLog(Base):
    def test_add_writes_one_schema_line(self):
        code, text = self.log_cmd(add_args(**{"--lens": "tests", "--pr": "7"}))
        self.assertEqual(code, 0, text)
        (row,) = self.lines()
        self.assertEqual(row["findings"], {"blocker": 0, "major": 0, "minor": 1})
        self.assertEqual((row["pr"], row["sha"], row["outcome"], row["lenses"]), (7, A, "approve", ["tests"]))
        self.assertRegex(row["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_add_refuses_bad_input_and_writes_nothing(self):
        bad = [{"--outcome": "APPROVE"}, {"--sha": "abc1234"}, {"--sha": "A" * 40}, {"--tier": "T9"},
               {"--round": "0"}, {"--repo": "noslash"}, {"--saw": "author-summary"},
               {"--saw": "transcript"}, {"--scope": "two words"}, {"--minor": "-1"},
               {"--blocker": "1"}, {"--decision": "d-1"}, {"--pr": "0"}, {"--branch": " "},
               {"--sha": A + "\n"}, {"--tier": "T2\n"}, {"--scope": "as_asked\n"},
               {"--at": "2026-01-01T00:00:00Z\n"}, {"--at": "2026-02-30T00:00:00Z"},
               {"--at": "2099-01-01T00:00:00Z"}, {"--reviewer-family": "two\n"},
               {"--at": "\u0662\u0660\u0662\u0665-01-01T00:00:00Z"}, {"--branch": "a\nb"},
               {"--branch": "a b"}, {"--round": "x"}, {"--branch": None}]
        for over in bad:
            with self.subTest(over=over):
                code, text = self.log_cmd(add_args(**over))
                self.assertEqual(code, 1, text)
                self.assertRegex(text, "REFUSED|error:")
        self.assertFalse(self.log.exists())

    def test_owner_accepted_needs_a_decision_and_an_earlier_review(self):
        code, text = self.log_cmd(add_args(outcome="owner-accepted"))
        self.assertEqual(code, 1, text)
        code, text = self.log_cmd(add_args(outcome="owner-accepted", **{"--decision": "q-12"}))
        self.assertEqual(code, 1, text)
        self.assertIn("last review line", text)
        self.assertEqual(self.log_cmd(add_args(sha=B, outcome="changes", **{"--major": "1"}))[0], 0)
        self.assertEqual(self.log_cmd(add_args(outcome="changes", **{"--major": "1", "--repo": "acme/other"}))[0], 0)
        accept = add_args(outcome="owner-accepted", **{"--decision": "q-12", "--major": "1"})
        self.assertEqual(self.log_cmd(accept)[0], 1)  # Another commit or repository does not count.
        self.assertEqual(self.log_cmd(add_args())[0], 0)
        self.assertEqual(self.log_cmd(accept)[0], 1)  # The last line is an approval: nothing to accept.
        self.assertEqual(self.log_cmd(add_args(outcome="changes", **{"--major": "1"}))[0], 0)
        self.assertEqual(self.log_cmd(add_args(**{"--round": "2"}))[0], 0)
        self.assertEqual(self.log_cmd(accept)[0], 1)  # An older changes line does not count.
        self.assertEqual(self.log_cmd(add_args(outcome="blocked", **{"--round": "3"}))[0], 0)
        with open(self.log, "a") as fh:
            fh.write("not json\n")
        self.assertEqual(self.log_cmd(accept)[0], 2)  # An unreadable line could hide the last verdict.
        self.log.write_text("".join(l + "\n" for l in self.log.read_text().splitlines() if l != "not json"))
        before = self.log.read_bytes()
        code, text = self.log_cmd(accept)
        self.assertEqual(code, 0, text)
        self.assertEqual(self.lines()[-1]["decision"], "q-12")
        self.assertTrue(self.log.read_bytes().startswith(before))  # Earlier lines are byte for byte.

    def test_append_keeps_earlier_lines_and_mends_a_missing_newline(self):
        self.log.write_text('{"keep":"me"}')
        self.assertEqual(self.log_cmd(add_args())[0], 0)
        rows = self.lines()
        self.assertEqual(rows[0], {"keep": "me"})
        self.assertEqual(rows[1]["sha"], A)

    def test_set_pr_is_blocked_by_an_unreadable_line(self):
        self.assertEqual(self.log_cmd(add_args())[0], 0)
        with open(self.log, "a") as fh:
            fh.write("not json\n")
        before = self.log.read_bytes()
        self.assertEqual(self.log_cmd(["set-pr", "--repo", REPO, "--sha", A, "--pr", "41"])[0], 2)
        self.assertEqual(self.log.read_bytes(), before)

    def test_set_pr_appends_a_copy(self):
        self.assertEqual(self.log_cmd(add_args())[0], 0)
        code, text = self.log_cmd(["set-pr", "--repo", REPO, "--sha", A, "--pr", "41"])
        self.assertEqual(code, 0, text)
        first, second = self.lines()
        self.assertIsNone(first["pr"])
        self.assertEqual((second["pr"], second["amends"], second["at"]), (41, "pr", first["at"]))
        self.assertEqual(self.log_cmd(["set-pr", "--repo", REPO, "--sha", A, "--pr", "41"])[0], 0)
        self.assertEqual(len(self.lines()), 2)
        self.assertEqual(self.log_cmd(["set-pr", "--repo", REPO, "--sha", A, "--pr", "42"])[0], 1)
        self.assertEqual(self.log_cmd(["set-pr", "--repo", REPO, "--sha", B, "--pr", "41"])[0], 1)

    def test_check_reports_bad_lines_as_blocked(self):
        self.assertEqual(self.log_cmd(add_args())[0], 0)
        self.assertEqual(self.log_cmd(["check"])[0], 0)
        with open(self.log, "a") as fh:
            fh.write('{"repo":"acme/shop","sha":"%s","at":"2026-01-01","outcome":"APPROVE"}\n' % A)
            fh.write("not json\n")
        code, text = self.log_cmd(["check"])
        self.assertEqual(code, 2, text)
        self.assertIn("line 2", text)
        self.assertIn("line 3", text)

    @unittest.skipUnless(os.path.exists("/dev/full"), "no /dev/full on this host")
    def test_output_that_cannot_be_written_is_exit_2(self):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        cases = ((HERE / "review_log.py", ["check"]),
                 (HERE / "review_log.py", add_args()),
                 (HERE / "review_log.py", ["set-pr", "--repo", REPO, "--sha", A, "--pr", "4"]),
                 (HERE / "foundry_gate.py", ["merge", "--repo", REPO, "--sha", A]))
        for script, argv in cases:
            with self.subTest(script=script.name), open("/dev/full", "w") as full:
                done = subprocess.run([sys.executable, str(script), *argv], env=env, stdout=full,
                                      stderr=subprocess.PIPE, text=True)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                self.assertNotIn("Exception ignored", done.stderr)
        self.assertEqual(self.lines()[-1]["pr"], 4)  # The lines were written; only the message was lost.
        for script, argv in ((HERE / "foundry_gate.py", ["merge", "--repo", REPO, "--sha", A]),
                             (HERE / "review_log.py", ["check"])):
            closed = subprocess.run([sys.executable, str(script), *argv], env=env, stdout=None,
                                    stderr=subprocess.PIPE, text=True, preexec_fn=lambda: os.close(1))
            self.assertEqual(closed.returncode, 2, closed.stderr)
            self.assertIn("stdout is closed", closed.stderr)

    def test_blocked_without_an_overlay(self):
        with mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": ""}):
            self.assertEqual(self.log_cmd(add_args())[0], 2)
            self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", A])[0], 2)


class MergeGate(Base):
    def write(self, *rows):
        with open(self.log, "a") as fh:
            for row in rows:
                fh.write(json.dumps(row) + "\n")

    def row(self, sha, outcome, at, repo=REPO):
        return {"at": at, "repo": repo, "branch": "feat/x", "sha": sha, "outcome": outcome, "round": 1}

    def test_no_line_is_refused(self):
        code, text = self.gate(["merge", "--repo", REPO, "--sha", A])
        self.assertEqual(code, 1, text)
        self.write(self.row(A, "approve", "2026-01-01T00:00:00Z", repo="acme/other"),
                   self.row(B, "approve", "2026-01-01T00:00:00Z"))
        code, text = self.gate(["merge", "--repo", REPO, "--sha", A])
        self.assertEqual(code, 1, text)
        self.assertIn("no review line", text)

    def test_approve_and_owner_accepted_pass(self):
        for outcome in ("approve", "owner-accepted"):
            with self.subTest(outcome=outcome):
                self.log.write_text("")
                self.write(self.row(A, outcome, "2026-01-01T00:00:00Z"))
                code, text = self.gate(["merge", "--repo", "Acme/Shop", "--sha", A])
                self.assertEqual(code, 0, text)
                self.assertIn("PASS", text)

    def test_the_latest_line_for_the_head_decides(self):
        self.write(self.row(A, "approve", "2026-01-01T00:00:00Z"),
                   self.row(A, "changes", "2026-01-02T00:00:00Z"))
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", A])[0], 1)
        self.write(self.row(A, "owner-accepted", "2026-01-03T00:00:00Z"))
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", A])[0], 0)
        self.write(self.row(A, "blocked", "2026-01-03T00:00:00Z"))  # Same time: the later line wins.
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", A])[0], 1)

    def test_order_of_writing_decides_not_the_time_on_the_line(self):
        self.write(self.row(A, "approve", "2099-01-01T00:00:00Z"),
                   self.row(A, "changes", "2026-01-02T00:00:00Z"))
        code, text = self.gate(["merge", "--repo", REPO, "--sha", A])
        self.assertEqual(code, 1, text)

    def test_a_short_commit_id_in_the_log_can_refuse_but_never_pass(self):
        self.write(self.row(A[:7], "approve", "2026-01-01T00:00:00Z"))
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", A])[0], 1)
        self.write(self.row(A, "approve", "2026-01-02T00:00:00Z"))
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", A])[0], 0)
        self.write(self.row(A[:7], "changes", "2026-01-03T00:00:00Z"))
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", A])[0], 1)

    def test_help_is_never_exit_0(self):
        with mock.patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", A, "-h"])[0], 2)

    def test_the_gate_leaves_the_log_alone_and_shows_no_traceback(self):
        self.write(self.row(A, "approve", "2026-01-01T00:00:00Z"))
        before = self.log.read_bytes()
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", A])[0], 0)
        self.assertEqual(self.log.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.log.parent.iterdir()), ["reviews.jsonl"])
        self.log.write_bytes(b"\xff\xfe not text\n")
        code, text = self.gate(["merge", "--repo", REPO, "--sha", A])
        self.assertEqual(code, 2, text)
        self.assertNotIn("Traceback", text)
        with mock.patch.object(rl, "read_minimal", side_effect=RuntimeError("boom")):
            code, text = self.gate(["merge", "--repo", REPO, "--sha", A])
        self.assertEqual(code, 2, text)
        self.assertIn("BLOCKED", text)

    def test_a_bad_line_blocks(self):
        self.write(self.row(A, "approve", "2026-01-01T00:00:00Z"), self.row(B, "APPROVE", "2026-01-01T00:00:00Z"))
        code, text = self.gate(["merge", "--repo", REPO, "--sha", A])
        self.assertEqual(code, 2, text)

    def test_bad_arguments(self):
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", "abc"])[0], 1)
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", A + "\n"])[0], 1)
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", A, "--base", "refs/heads/main"])[0], 1)
        self.assertEqual(self.gate(["merge", "--repo", REPO])[0], 2)


class WithGit(Base):
    def setUp(self):
        super().setUp()
        self.repo = pathlib.Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.commit("base.txt", "one\n", "base")

    def git(self, *args):
        done = subprocess.run(["git", *args], cwd=self.repo, env=dict(os.environ, **GIT_ENV),
                              capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def commit(self, name, text, message):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        self.git("add", "--", name)
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")


class MergeGateSameChange(WithGit):
    def reviewed_then_base_merged_in(self):
        self.git("checkout", "-q", "-b", "feat/x")
        reviewed = self.commit("feature.txt", "feature\n", "feature")
        self.git("checkout", "-q", "main")
        self.commit("other.txt", "other\n", "main moves")
        self.git("checkout", "-q", "feat/x")
        self.git("merge", "-q", "--no-edit", "main")
        return reviewed, self.git("rev-parse", "HEAD")

    def test_head_that_only_merged_the_base_passes_on_the_reviewed_commit(self):
        reviewed, head = self.reviewed_then_base_merged_in()
        self.assertNotEqual(reviewed, head)
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", head])[0], 1)  # No checkout given.
        code, text = self.gate(["merge", "--repo", REPO, "--sha", head, "--repo-dir", str(self.repo),
                                "--base", "refs/heads/main"])
        self.assertEqual(code, 0, text)
        self.assertIn("only merged the base", text)

    def test_branch_and_pr_limit_which_lines_are_compared(self):
        reviewed, head = self.reviewed_then_base_merged_in()
        self.assertEqual(self.log_cmd(add_args(sha=reviewed, **{"--pr": "9"}))[0], 0)
        base = ["merge", "--repo", REPO, "--sha", head, "--repo-dir", str(self.repo), "--base", "refs/heads/main"]
        self.assertEqual(self.gate(base + ["--branch", "feat/x"])[0], 0)
        self.assertEqual(self.gate(base + ["--pr", "9"])[0], 0)
        self.assertEqual(self.gate(base + ["--branch", "feat/other", "--pr", "9"])[0], 0)
        self.assertEqual(self.gate(base + ["--branch", "feat/other"])[0], 1)
        self.assertEqual(self.gate(base + ["--pr", "10"])[0], 1)

    def test_a_new_change_after_review_is_refused(self):
        reviewed, _ = self.reviewed_then_base_merged_in()
        head = self.commit("feature.txt", "feature\nmore\n", "after review")
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        code, text = self.gate(["merge", "--repo", REPO, "--sha", head, "--repo-dir", str(self.repo),
                                "--base", "refs/heads/main"])
        self.assertEqual(code, 1, text)

    def run_gate(self, head):
        return self.gate(["merge", "--repo", REPO, "--sha", head, "--repo-dir", str(self.repo), "--base", "refs/heads/main"])

    def test_a_whitespace_only_change_after_review_is_refused(self):
        self.git("checkout", "-q", "-b", "feat/x")
        reviewed = self.commit("pay.py", "if admin:\n    refund()\n", "feature")
        head = self.commit("pay.py", "if admin:\n    pass\nrefund()\n".replace("    pass\n", ""), "dedent")
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        code, text = self.run_gate(head)
        self.assertEqual(code, 1, text)

    def test_moving_the_reviewed_lines_is_refused(self):
        self.commit("conf.ini", "[staging]\nkey = 1\n\n[production]\nkey = 1\n", "conf")
        self.git("checkout", "-q", "-b", "feat/x")
        reviewed = self.commit("conf.ini", "[staging]\nkey = 1\ndebug = true\n\n[production]\nkey = 1\n", "staging")
        head = self.commit("conf.ini", "[staging]\nkey = 1\n\n[production]\nkey = 1\ndebug = true\n", "production")
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        self.assertEqual(self.run_gate(head)[0], 1)

    def test_a_merge_edited_by_hand_is_refused(self):
        self.git("checkout", "-q", "-b", "feat/x")
        reviewed = self.commit("feature.txt", "feature\n", "feature")
        self.git("checkout", "-q", "main")
        self.commit("other.txt", "other\n", "main moves")
        self.git("checkout", "-q", "feat/x")
        self.git("merge", "-q", "--no-commit", "--no-ff", "main")
        (self.repo / "feature.txt").write_text("feature\nslipped in\n")
        self.git("add", "--", "feature.txt")
        self.git("commit", "-q", "-m", "merge")
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        self.assertEqual(self.run_gate(head)[0], 1)

    def test_merging_another_branch_in_is_refused(self):
        self.git("checkout", "-q", "-b", "side")
        self.commit("side.txt", "side\n", "side work, never reviewed")
        self.git("checkout", "-q", "main")
        self.git("checkout", "-q", "-b", "feat/x")
        reviewed = self.commit("feature.txt", "feature\n", "feature")
        self.git("merge", "-q", "--no-edit", "side")
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        self.assertEqual(self.run_gate(head)[0], 1)

    def test_a_replace_object_does_not_fool_the_gate(self):
        reviewed, merged = self.reviewed_then_base_merged_in()
        self.git("checkout", "-q", "-b", "evil", reviewed)
        head = self.commit("extra.txt", "extra\n", "after review")
        self.git("replace", head, merged)  # With replace objects on, the head would read as the clean merge.
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        self.assertEqual(self.run_gate(merged)[0], 0)
        self.assertEqual(self.run_gate(head)[0], 1)

    def test_inherited_git_variables_do_not_move_the_gate_to_another_repository(self):
        reviewed, head = self.reviewed_then_base_merged_in()
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        other = pathlib.Path(self.tmp.name) / "elsewhere"
        other.mkdir()
        with mock.patch.dict(os.environ, {"GIT_DIR": str(other), "GIT_WORK_TREE": str(other),
                                          "GIT_OBJECT_DIRECTORY": str(other)}):
            code, text = self.run_gate(head)
        self.assertEqual(code, 0, text)

    def test_merging_an_older_commit_of_the_branch_with_the_base_is_refused(self):
        # The base fixes a line. The branch made the same fix, then undid it before review.
        # Merging the branch's older commit with the base, then that into the reviewed commit,
        # makes two clean merges whose result drops the base's fix.
        self.commit("auth.py", "check = False\n", "start")
        self.git("checkout", "-q", "-b", "feat/x")
        older = self.commit("auth.py", "check = True\n", "same fix on the branch")
        self.commit("auth.py", "check = False\n", "undo")
        reviewed = self.commit("feature.txt", "feature\n", "feature")
        self.git("checkout", "-q", "main")
        self.commit("auth.py", "check = True\n", "the fix")
        self.git("checkout", "-q", "-b", "side", older)
        self.git("merge", "-q", "--no-edit", "main")
        self.git("checkout", "-q", "feat/x")
        self.git("merge", "-q", "--no-edit", "side")
        head = self.git("rev-parse", "HEAD")
        self.assertEqual((self.repo / "auth.py").read_text(), "check = False\n")  # The fix is gone.
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        code, text = self.run_gate(head)
        self.assertEqual(code, 1, text)

    def test_a_tag_named_like_the_base_cannot_stand_in_for_it(self):
        self.git("checkout", "-q", "-b", "feat/x")
        reviewed = self.commit("feature.txt", "feature\n", "feature")
        self.git("checkout", "-q", "-b", "side", "main")
        unreviewed = self.commit("evil.txt", "evil\n", "never reviewed")
        self.git("checkout", "-q", "feat/x")
        self.git("merge", "-q", "--no-edit", "side")
        head = self.git("rev-parse", "HEAD")
        self.git("tag", "main", unreviewed)
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        call = ["merge", "--repo", REPO, "--sha", head, "--repo-dir", str(self.repo), "--base"]
        code, text = self.gate(call + ["main"])
        self.assertEqual(code, 1, text)
        self.assertIn("full ref name", text)
        self.assertEqual(self.gate(call + ["refs/heads/main"])[0], 1)
        self.assertEqual(self.gate(call + [unreviewed])[0], 0)  # A full commit id is taken as given.
        # A tag or branch whose own name looks like a full ref must not be found either.
        self.git("tag", "refs/remotes/origin/main", unreviewed)
        self.git("branch", "refs/remotes/up/main", unreviewed)
        for name in ("refs/remotes/origin/main", "refs/remotes/up/main"):
            code, text = self.gate(call + [name])
            self.assertEqual(code, 2, text)
            self.assertIn("does not exist", text)
        for name in ("refs/heads/feat/x^2", "refs/heads/main~0", "refs/heads/main@{0}",
                     "refs/heads/main^{/never}", "refs/heads/../heads/main", "refs/heads/main:evil.txt",
                     "refs/heads//main", "refs/heads/main/", "refs/heads/main."):
            code, text = self.gate(call + [name])
            self.assertEqual(code, 1, name + text)

    def test_the_base_is_read_once(self):
        reviewed, head = self.reviewed_then_base_merged_in()
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        real, seen = fg.git_code, []

        def watch(repo_dir, *args, **kw):
            seen.append(args)
            return real(repo_dir, *args, **kw)

        with mock.patch.object(fg, "git_code", side_effect=watch):
            self.assertEqual(self.run_gate(head)[0], 0)
        named = [a for a in seen if any("refs/heads/main" in str(part) for part in a)]
        self.assertEqual([a[0] for a in named], ["show-ref"])

    def test_a_trial_merge_that_cannot_run_is_blocked(self):
        reviewed, head = self.reviewed_then_base_merged_in()
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        real = fg.git_code

        def empty(repo_dir, *args, **kw):
            return (1, b"") if args[0] == "merge-tree" else real(repo_dir, *args, **kw)

        with mock.patch.object(fg, "git_code", side_effect=empty):
            code, text = self.run_gate(head)
        self.assertEqual(code, 2, text)
        tree = self.git("rev-parse", head + "^{tree}").encode()

        def answer(exit_code, output):
            def run(repo_dir, *args, **kw):
                return (exit_code, output) if args[0] == "merge-tree" else real(repo_dir, *args, **kw)
            return run

        # An exit code that is neither clean nor conflict is BLOCKED, whatever it printed.
        with mock.patch.object(fg, "git_code", side_effect=answer(2, tree + b"\n")):
            self.assertEqual(self.run_gate(head)[0], 2)
        # A conflict is REFUSED even when the tree it printed equals the head's tree.
        with mock.patch.object(fg, "git_code", side_effect=answer(1, tree + b"\n")):
            self.assertEqual(self.run_gate(head)[0], 1)
        # Bytes that are not UTF-8 in the conflict list do not turn a refusal into a failure.
        with mock.patch.object(fg, "git_code", side_effect=answer(1, tree + b"\ncaf\xe9.txt\n")):
            code, text = self.run_gate(head)
        self.assertEqual(code, 1, text)
        self.assertNotIn("unexpected", text)

    def test_a_conflict_resolved_by_hand_is_refused_not_blocked(self):
        self.commit("shared.txt", "one\n", "shared")
        self.git("checkout", "-q", "-b", "feat/x")
        reviewed = self.commit("shared.txt", "branch\n", "branch side")
        self.git("checkout", "-q", "main")
        self.commit("shared.txt", "main\n", "main side")
        self.git("checkout", "-q", "feat/x")
        subprocess.run(["git", "merge", "-q", "--no-edit", "main"], cwd=self.repo,
                       env=dict(os.environ, **GIT_ENV), capture_output=True)
        (self.repo / "shared.txt").write_text("resolved by hand\n")
        self.git("add", "--", "shared.txt")
        self.git("commit", "-q", "-m", "merge")
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        self.assertEqual(self.run_gate(head)[0], 1)

    def test_the_gate_writes_nothing_into_the_checkout(self):
        self.git("checkout", "-q", "-b", "feat/x")
        reviewed = self.commit("feature.txt", "feature\n", "feature")
        self.git("checkout", "-q", "main")
        self.commit("other.txt", "other\n", "main moves")
        self.git("checkout", "-q", "feat/x")
        self.git("merge", "-q", "--no-commit", "--no-ff", "main")
        (self.repo / "feature.txt").write_text("feature\nslipped in\n")
        self.git("add", "--", "feature.txt")
        self.git("commit", "-q", "-m", "merge")
        head = self.git("rev-parse", "HEAD")
        self.git("gc", "-q", "--prune=now")  # Drops the honest merge tree that the merge left behind.
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)

        def snapshot():
            return {str(p.relative_to(self.repo)): hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in (self.repo / ".git").rglob("*") if p.is_file()}

        before = snapshot()
        self.assertEqual(self.run_gate(head)[0], 1)
        self.assertEqual(snapshot(), before)

    def test_a_git_failure_is_blocked_never_refused_or_passed(self):
        reviewed, head = self.reviewed_then_base_merged_in()
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        real = fg.git_code

        def broken(name):
            def run(repo_dir, *args, **kw):
                return (128, b"") if args[0] == name else real(repo_dir, *args, **kw)
            return run

        for name in ("merge-base", "merge-tree"):
            with self.subTest(command=name), mock.patch.object(fg, "git_code", side_effect=broken(name)):
                code, text = self.run_gate(head)
                self.assertEqual(code, 2, text)

    def test_a_merge_of_three_is_refused(self):
        self.git("checkout", "-q", "-b", "base2")
        self.commit("two.txt", "two\n", "second base line")
        self.git("checkout", "-q", "main")
        self.commit("one.txt", "one\n", "main moves")
        self.git("merge", "-q", "--no-edit", "base2")
        self.git("checkout", "-q", "-b", "feat/x", "main~2")
        reviewed = self.commit("feature.txt", "feature\n", "feature")
        self.git("merge", "-q", "--no-edit", "main^1", "main^2")
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(len(self.git("rev-list", "--parents", "-n", "1", head).split()), 4)
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        self.assertEqual(self.run_gate(head)[0], 1)

    def test_a_base_commit_that_contains_the_reviewed_commit_is_refused(self):
        self.git("checkout", "-q", "-b", "feat/x")
        reviewed = self.commit("feature.txt", "feature\n", "feature")
        self.git("checkout", "-q", "main")
        self.commit("other.txt", "other\n", "main moves")
        self.git("merge", "-q", "--no-edit", "--no-ff", "feat/x")
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        self.assertEqual(self.run_gate(head)[0], 1)

    def test_a_short_commit_id_in_the_log_is_never_walked(self):
        reviewed, head = self.reviewed_then_base_merged_in()
        with open(self.log, "a") as fh:
            fh.write(json.dumps({"at": "2026-01-01T00:00:00Z", "repo": REPO, "branch": "feat/x",
                                 "sha": reviewed[:7], "outcome": "approve", "round": 1}) + "\n")
        self.assertEqual(self.run_gate(head)[0], 1)

    def test_same_change_takes_the_latest_matching_line(self):
        reviewed, head = self.reviewed_then_base_merged_in()
        self.assertEqual(self.log_cmd(add_args(sha=reviewed))[0], 0)
        self.assertEqual(self.log_cmd(add_args(sha=reviewed, outcome="changes", **{"--round": "2"}))[0], 0)
        code, text = self.gate(["merge", "--repo", REPO, "--sha", head, "--repo-dir", str(self.repo),
                                "--base", "refs/heads/main"])
        self.assertEqual(code, 1, text)

    def test_unknown_commits_in_the_log_are_skipped_and_a_bad_checkout_blocks(self):
        _, head = self.reviewed_then_base_merged_in()
        self.assertEqual(self.log_cmd(add_args(sha=B))[0], 0)
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", head, "--repo-dir", str(self.repo),
                                    "--base", "refs/heads/main"])[0], 1)
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", head, "--repo-dir",
                                    str(self.overlay), "--base", "refs/heads/main"])[0], 2)
        self.assertEqual(self.gate(["merge", "--repo", REPO, "--sha", head, "--repo-dir", str(self.repo),
                                    "--base", "refs/heads/nope"])[0], 2)


class PushGate(WithGit):
    def take(self, ticket, paths, holder="me@host:1", branch="feat/x"):
        argv = ["take", "--repo", REPO, "--ticket", ticket, "--holder", holder, "--branch", branch]
        for p in paths:
            argv += ["--path", p]
        self.assertEqual(claim.main(argv, io.StringIO()), 0)

    def push(self, head, *extra):
        return self.gate(["push", "--repo", REPO, "--sha", head, "--branch", "feat/x",
                          "--repo-dir", str(self.repo), "--base", "refs/heads/main", *extra])

    def branch(self):
        self.git("checkout", "-q", "-b", "feat/x")
        self.commit("src/a.py", "a\n", "a")
        return self.commit("docs/b.md", "b\n", "b")

    def test_no_claim_for_the_branch_is_refused(self):
        head = self.branch()
        self.take("T-1", ["src", "docs"], branch="feat/other")
        code, text = self.push(head)
        self.assertEqual(code, 1, text)
        self.assertIn("no live claim", text)

    def test_files_inside_the_claim_pass(self):
        head = self.branch()
        self.take("T-1", ["src", "docs/b.md"])
        code, text = self.push(head)
        self.assertEqual(code, 0, text)
        self.assertIn("2 files inside T-1", text)

    def test_a_file_outside_the_claim_is_refused_unless_allowed(self):
        head = self.branch()
        self.take("T-1", ["src"])
        code, text = self.push(head)
        self.assertEqual(code, 1, text)
        self.assertIn("OUTSIDE CLAIM docs/b.md", text)
        code, text = self.push(head, "--allow", "docs/b.md")
        self.assertEqual(code, 0, text)
        self.assertIn("allowed outside the claim: docs/b.md", text)

    def test_another_holders_claim_on_a_changed_file_is_refused(self):
        head = self.branch()
        self.take("T-1", ["src"])
        self.take("T-2", ["docs"], holder="them@host:2", branch="feat/y")
        code, text = self.push(head, "--allow", "docs/b.md")
        self.assertEqual(code, 0, text)  # Allowed on purpose: the caller named the file.
        code, text = self.push(head)
        self.assertEqual(code, 1, text)
        self.assertIn("CONFLICT docs/b.md is in T-2", text)

    def test_another_holders_claim_inside_the_own_claim_is_refused(self):
        head = self.branch()
        self.take("T-1", ["src", "docs"])
        folder = claim.claims_dir()
        moment = claim.now()
        claim.write_claim(claim.claim_file(folder, REPO, "T-9"), {
            "repo": REPO, "ticket": "T-9", "paths": ["docs/b.md"], "holder": "them@host:2",
            "branch": "feat/y", "taken_at": claim.stamp(moment),
            "expires_at": claim.stamp(moment + datetime.timedelta(hours=1))})
        code, text = self.push(head)
        self.assertEqual(code, 1, text)
        self.assertNotIn("OUTSIDE CLAIM", text)
        self.assertIn("CONFLICT docs/b.md is in T-9", text)

    def test_holder_limits_which_claims_are_the_pushers_own(self):
        head = self.branch()
        self.take("T-1", ["src"])
        self.take("T-2", ["docs"], holder="them@host:2")  # Same branch name, another holder.
        self.assertEqual(self.push(head)[0], 0)
        code, text = self.push(head, "--holder", "me@host:1")
        self.assertEqual(code, 1, text)
        self.assertIn("CONFLICT docs/b.md is in T-2", text)

    def test_push_reads_the_base_once(self):
        head = self.branch()
        self.take("T-1", ["src", "docs"])
        real, seen = fg.git_code, []

        def watch(repo_dir, *args, **kw):
            seen.append(args)
            return real(repo_dir, *args, **kw)

        with mock.patch.object(fg, "git_code", side_effect=watch):
            self.assertEqual(self.push(head)[0], 0)
        named = [a for a in seen if any("refs/heads/main" in str(part) for part in a)]
        self.assertEqual([a[0] for a in named], ["show-ref"])

    def test_push_base_must_be_a_full_ref(self):
        head = self.branch()
        self.take("T-1", ["src", "docs"])
        self.git("tag", "main", head)
        code, text = self.gate(["push", "--repo", REPO, "--sha", head, "--branch", "feat/x",
                                "--repo-dir", str(self.repo), "--base", "main"])
        self.assertEqual(code, 1, text)
        self.assertIn("full ref name", text)

    def test_a_head_with_no_changed_file_is_refused(self):
        head = self.branch()
        self.take("T-1", ["src", "docs"])
        code, text = self.gate(["push", "--repo", REPO, "--sha", head, "--branch", "feat/x",
                                "--repo-dir", str(self.repo), "--base", "refs/heads/feat/x"])
        self.assertEqual(code, 1, text)
        self.assertIn("check the base", text)

    def test_an_expired_claim_does_not_count(self):
        head = self.branch()
        self.take("T-1", ["src", "docs"])
        later = claim.now() + datetime.timedelta(hours=claim.MAX_HOURS + 1)
        with mock.patch.object(claim, "now", return_value=later):
            self.assertEqual(self.push(head)[0], 1)

    def test_blocked_when_the_checkout_or_base_is_wrong(self):
        head = self.branch()
        self.take("T-1", ["src", "docs"])
        self.assertEqual(self.gate(["push", "--repo", REPO, "--sha", head, "--branch", "feat/x",
                                    "--repo-dir", str(self.overlay), "--base", "refs/heads/main"])[0], 2)
        self.assertEqual(self.gate(["push", "--repo", REPO, "--sha", head, "--branch", "feat/x",
                                    "--repo-dir", str(self.repo), "--base", "refs/heads/nope"])[0], 2)


class StatusKnowsOwnerAccepted(unittest.TestCase):
    def test_outcome_is_known_and_counts_as_ready(self):
        import foundry_status as fs
        self.assertIn("owner-accepted", fs.OUTCOMES)
        self.assertEqual(set(rl.OUTCOMES), fs.OUTCOMES)
        item = {"review": {"outcome": "owner-accepted"}}
        self.assertEqual(fs.stage_of(item, claim.now(), 3), "ready-to-push")


class PolicyAndAcceptanceGate(WithGit):
    def write_policy(self, data):
        (self.overlay / "protected-paths.json").write_text(json.dumps(data), encoding="utf-8")

    def take(self, ticket, paths, branch="feat/x"):
        argv = ["take", "--repo", REPO, "--ticket", ticket, "--holder", "me@host:1", "--branch", branch]
        for p in paths:
            argv += ["--path", p]
        self.assertEqual(claim.main(argv, io.StringIO()), 0)

    def test_push_refuses_protected_and_tier3_escalation(self):
        self.write_policy({"protected": [".github/workflows/**"], "tier3": ["**/payments/**"]})
        self.git("checkout", "-q", "-b", "feat/x")
        head1 = self.commit(".github/workflows/ci.yml", "name: ci\n", "ci")
        self.take("T-1", [".github", "src"])
        code, text = self.gate(["push", "--repo", REPO, "--sha", head1, "--branch", "feat/x",
                                "--repo-dir", str(self.repo), "--base", "refs/heads/main"])
        self.assertEqual(code, 1, text)
        self.assertIn("PROTECTED .github/workflows/ci.yml", text)
        code, text = self.gate(["push", "--repo", REPO, "--sha", head1, "--branch", "feat/x",
                                "--repo-dir", str(self.repo), "--base", "refs/heads/main",
                                "--allow-protected", "dec-1"])
        self.assertEqual(code, 0, text)
        head2 = self.commit("src/payments/charge.ts", "export {};\n", "pay")
        code, text = self.gate(["push", "--repo", REPO, "--sha", head2, "--branch", "feat/x",
                                "--repo-dir", str(self.repo), "--base", "refs/heads/main",
                                "--allow-protected", "dec-1", "--tier", "T2"])
        self.assertEqual(code, 1, text)
        self.assertIn("TIER3 src/payments/charge.ts", text)
        code, text = self.gate(["push", "--repo", REPO, "--sha", head2, "--branch", "feat/x",
                                "--repo-dir", str(self.repo), "--base", "refs/heads/main",
                                "--allow-protected", "dec-1", "--tier", "T3"])
        self.assertEqual(code, 0, text)

    def test_merge_checks_acceptance_and_tier3_owner_approval(self):
        self.write_policy({"protected": [], "tier3": ["**/payments/**"]})
        self.git("checkout", "-q", "-b", "feat/x")
        head = self.commit("src/payments/charge.ts", "export {};\n", "pay")
        self.assertEqual(self.log_cmd(add_args(sha=head, **{"--tier": "T2"}))[0], 0)
        acc = pathlib.Path(self.tmp.name) / "acc.json"
        acc.write_text(json.dumps({"ticket": "T-1", "items": [
            {"id": "A1", "criterion": "pay works", "test": "t1", "state": "open", "evidence": ""}]}))
        code, text = self.gate(["merge", "--repo", REPO, "--sha", head, "--repo-dir", str(self.repo),
                                "--base", "refs/heads/main", "--acceptance", str(acc)])
        self.assertEqual(code, 1, text)
        self.assertIn("OPEN ACCEPTANCE A1", text)
        acc.write_text(json.dumps({"ticket": "T-1", "items": [
            {"id": "A1", "criterion": "pay works", "test": "t1", "state": "done", "evidence": "ok"}]}))
        code, text = self.gate(["merge", "--repo", REPO, "--sha", head, "--repo-dir", str(self.repo),
                                "--base", "refs/heads/main", "--acceptance", str(acc)])
        self.assertEqual(code, 1, text)
        self.assertIn("T3 requires --owner-approved", text)
        code, text = self.gate(["merge", "--repo", REPO, "--sha", head, "--repo-dir", str(self.repo),
                                "--base", "refs/heads/main", "--acceptance", str(acc),
                                "--owner-approved", "dec-9"])
        self.assertEqual(code, 0, text)

    def test_merge_invalid_acceptance_is_blocked(self):
        self.git("checkout", "-q", "-b", "feat/x")
        head = self.commit("a.txt", "a\n", "a")
        self.assertEqual(self.log_cmd(add_args(sha=head))[0], 0)
        code, text = self.gate(["merge", "--repo", REPO, "--sha", head, "--acceptance",
                                str(pathlib.Path(self.tmp.name) / "missing.json")])
        self.assertEqual(code, 2, text)


class ReviewRoundCap(Base):
    def test_review_log_refuses_round_above_cap_without_owner_approval(self):
        code, text = self.log_cmd(add_args(outcome="changes", **{"--round": "3", "--major": "1"}))
        self.assertEqual(code, 1, text)
        self.assertIn("exceeds max review rounds", text)
        code, text = self.log_cmd(add_args(outcome="approve", **{"--round": "3"}))
        self.assertEqual(code, 1, text)
        self.assertIn("exceeds max review rounds", text)
        self.assertFalse(self.log.exists())

    def test_review_log_refuses_third_review_after_two_changes_even_if_round_reset(self):
        self.assertEqual(self.log_cmd(add_args(sha=A, outcome="changes", **{"--round": "1", "--major": "1"}))[0], 0)
        self.assertEqual(self.log_cmd(["set-pr", "--repo", REPO, "--sha", A, "--pr", "12"])[0], 0)
        self.assertEqual(self.log_cmd(add_args(sha=B, outcome="changes", **{"--round": "2", "--major": "1"}))[0], 0)
        # Attempting to reset --round 1 to dodge the cap is still refused.
        code, text = self.log_cmd(add_args(sha=B, outcome="approve", **{"--round": "1"}))
        self.assertEqual(code, 1, text)
        self.assertIn("consecutive changes reviews", text)
        # Another branch in the same repo is unaffected.
        self.assertEqual(self.log_cmd(add_args(sha=B, outcome="approve", **{"--branch": "feat/other", "--round": "1"}))[0], 0)
        # Passing --owner-approved unlocks continuation and records owner_approved.
        code, text = self.log_cmd(add_args(sha=B, outcome="approve", **{"--round": "3", "--owner-approved": "dec-42"}))
        self.assertEqual(code, 0, text)
        self.assertEqual(self.lines()[-1]["owner_approved"], "dec-42")
        # Bad --owner-approved values are refused.
        code, text = self.log_cmd(add_args(sha=B, outcome="approve", **{"--round": "3", "--owner-approved": "bad value"}))
        self.assertEqual(code, 1, text)

    def test_review_log_allows_blocked_above_cap_and_owner_accepted(self):
        self.assertEqual(self.log_cmd(add_args(sha=A, outcome="changes", **{"--round": "1", "--major": "1"}))[0], 0)
        self.assertEqual(self.log_cmd(add_args(sha=A, outcome="changes", **{"--round": "2", "--major": "1"}))[0], 0)
        self.assertEqual(self.log_cmd(add_args(sha=A, outcome="blocked", **{"--round": "3", "--blocker": "1"}))[0], 0)
        self.assertEqual(self.log_cmd(add_args(sha=A, outcome="owner-accepted", **{"--round": "3", "--decision": "dec-9"}))[0], 0)

    def test_merge_gate_refuses_round_above_cap_without_owner_approval(self):
        legacy = {
            "at": "2026-12-07T10:00:00Z", "repo": REPO, "branch": "feat/x", "pr": 7, "sha": A,
            "tier": "T2", "round": 3, "author_family": "one", "reviewer_family": "two",
            "reviewer_saw": ["diff"], "lenses": [], "findings": {"blocker": 0, "major": 0, "minor": 0},
            "scope": "as_asked", "outcome": "approve",
        }
        self.log.write_text(json.dumps(legacy) + "\n", encoding="utf-8")
        code, text = self.gate(["merge", "--repo", REPO, "--sha", A])
        self.assertEqual(code, 1, text)
        self.assertIn("exceeds max review rounds", text)
        # Explicit --owner-approved on merge unlocks it.
        code, text = self.gate(["merge", "--repo", REPO, "--sha", A, "--owner-approved", "dec-77"])
        self.assertEqual(code, 0, text)
        # A review row already stamped with owner_approved passes merge without repeating the flag.
        self.log.write_text("", encoding="utf-8")
        self.assertEqual(self.log_cmd(add_args(sha=B, outcome="approve", **{"--round": "3", "--owner-approved": "dec-88"}))[0], 0)
        code, text = self.gate(["merge", "--repo", REPO, "--sha", B])
        self.assertEqual(code, 0, text)


if __name__ == "__main__":
    unittest.main()
