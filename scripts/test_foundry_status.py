"""Tests for scripts/foundry_status.py. Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts/test_foundry_status.py"""
import datetime
import io
import json
import os
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import claim  # noqa: E402
import foundry_status as fs  # noqa: E402

NOW = datetime.datetime(2026, 11, 23, 12, 0, 0, tzinfo=datetime.timezone.utc)
STUB = """#!/usr/bin/env python3
import json, os, sys
if os.environ.get("STUB_GH_FAIL"):
    print("gh: auth required", file=sys.stderr); sys.exit(4)
raw = open(os.environ["STUB_GH_PRS"]).read()
args = sys.argv[1:]
if os.environ.get("STUB_GH_LOG"):
    open(os.environ["STUB_GH_LOG"], "a").write(" ".join(args) + "\\n")
state = args[args.index("--state") + 1]
try:
    prs = json.loads(raw)
except ValueError:
    print(raw); sys.exit(0)
if not isinstance(prs, list):
    print(raw); sys.exit(0)
print(json.dumps([p for p in prs if p.get("state", "").lower() == state]))
"""


def pr(number, branch, state="OPEN", merged=None, login="alice", updated=None):
    out = {"number": number, "title": "t", "state": state, "headRefName": branch, "author": {"login": login},
           "url": "u", "mergedAt": merged, "isDraft": False}
    if updated:
        out["updatedAt"] = updated
    return out


def ago(**kw):
    return (NOW - datetime.timedelta(**kw)).strftime("%Y-%m-%dT%H:%M:%SZ")


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.overlay = root / "overlay"
        (self.overlay / "state" / "claims").mkdir(parents=True)
        (self.overlay / "state" / "heartbeats").mkdir(parents=True)
        (self.overlay / "reviews").mkdir()
        (self.overlay / "reviews" / "reviews.jsonl").write_text("")
        bindir = root / "bin"
        bindir.mkdir()
        gh = bindir / "gh"
        gh.write_text(STUB)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        self.prs = root / "prs.json"
        self.prs.write_text("[]")
        env = mock.patch.dict(os.environ, {
            "FOUNDRY_OVERLAY": str(self.overlay), "STUB_GH_PRS": str(self.prs),
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("STUB_GH_FAIL", None)
        for mod in (claim, fs.claim):
            p = mock.patch.object(mod, "now", lambda: NOW)
            p.start()
            self.addCleanup(p.stop)

    def take(self, ticket, branch, holder="a@tower:s1", hours="8", repo="o/r"):
        args = ["take", "--repo", repo, "--ticket", ticket, "--holder", holder, "--path", ticket.lower(),
                "--hours", hours]
        if branch:
            args += ["--branch", branch]
        self.assertEqual(claim.main(args, out=io.StringIO()), 0)

    def beat(self, session, ticket, state, action="", at=None):
        line = f"{at or ago(minutes=1)} worker {ticket} {state} {action}".rstrip()
        with open(self.overlay / "state" / "heartbeats" / f"{session}.log", "a") as fh:
            fh.write(line + "\n")

    def review(self, branch, outcome, at=None, repo="o/r"):
        line = {"at": at or ago(minutes=5), "repo": repo, "branch": branch, "sha": "abc1234", "round": 1,
                "outcome": outcome, "findings": {"blocker": 0, "major": 0, "minor": 0}}
        with open(self.overlay / "reviews" / "reviews.jsonl", "a") as fh:
            fh.write(json.dumps(line) + "\n")

    def set_prs(self, prs):
        self.prs.write_text(json.dumps(prs))

    def status(self, *extra):
        out = io.StringIO()
        code = fs.main(["--repo", "o/r", *extra], out=out)
        return code, json.loads(out.getvalue())

    def item(self, view, branch):
        found = [i for i in view["items"] if i["branch"] == branch]
        self.assertEqual(len(found), 1, view["items"])
        return found[0]

    def test_empty_overlay_is_clear(self):
        code, view = self.status()
        self.assertEqual(code, 0)
        self.assertEqual(view["items"], [])
        self.assertEqual(view["blocked_sources"], [])

    def test_claim_only_is_claimed_and_stale(self):
        self.take("T1", "b1")
        code, view = self.status()
        self.assertEqual(code, 0)
        i = self.item(view, "b1")
        self.assertEqual(i["stage"], "claimed")
        self.assertIn("stale", i["flags"])
        self.assertEqual(i["holder"], "a@tower:s1")

    def test_heartbeat_moves_stages(self):
        self.take("T1", "b1")
        for state, stage in (("working", "building"), ("waiting-ci", "building"),
                             ("waiting-review", "in-review"), ("waiting-owner", "waiting-owner"),
                             ("at-prompt", "waiting-owner")):
            with self.subTest(state=state):
                self.beat("s1", "T1", state, "doing it")
                i = self.item(self.status()[1], "b1")
                self.assertEqual(i["stage"], stage)
                self.assertNotIn("stale", i["flags"])

    def test_old_heartbeat_is_stale(self):
        self.take("T1", "b1")
        self.beat("s1", "T1", "working", at=ago(minutes=45))
        self.assertIn("stale", self.item(self.status()[1], "b1")["flags"])

    def test_review_outcomes(self):
        self.take("T1", "b1")
        self.review("b1", "changes")
        self.assertEqual(self.item(self.status()[1], "b1")["stage"], "in-review")
        self.review("b1", "approve")
        i = self.item(self.status()[1], "b1")
        self.assertEqual(i["stage"], "ready-to-push")
        self.assertEqual(i["review"]["sha"], "abc1234")

    def test_latest_review_wins_by_time_not_order(self):
        self.take("T1", "b1")
        self.review("b1", "approve", at=ago(minutes=1))
        self.review("b1", "changes", at=ago(hours=2))
        self.assertEqual(self.item(self.status()[1], "b1")["stage"], "ready-to-push")

    def test_blocked_flag(self):
        self.take("T1", "b1")
        self.review("b1", "blocked")
        self.assertIn("blocked", self.item(self.status()[1], "b1")["flags"])
        self.take("T2", "b2")
        self.beat("s2", "T2", "working", "verify BLOCKED: no network")
        self.assertIn("blocked", self.item(self.status()[1], "b2")["flags"])

    def test_waiting_on_niko_beats_review(self):
        self.take("T1", "b1")
        self.review("b1", "approve")
        self.beat("s1", "T1", "waiting-owner", "push approval")
        self.assertEqual(self.item(self.status()[1], "b1")["stage"], "waiting-owner")

    def test_prs_open_and_merged(self):
        self.set_prs([
            {"number": 5, "title": "t", "state": "OPEN", "headRefName": "alice/x", "author": {"login": "alice"},
             "url": "u", "mergedAt": None, "isDraft": False},
            {"number": 6, "title": "t", "state": "MERGED", "headRefName": "done", "author": {"login": "me"},
             "url": "u", "mergedAt": ago(days=1), "isDraft": False},
            {"number": 7, "title": "t", "state": "MERGED", "headRefName": "old", "author": {"login": "me"},
             "url": "u", "mergedAt": ago(days=10), "isDraft": False},
            {"number": 8, "title": "t", "state": "CLOSED", "headRefName": "gone", "author": {"login": "me"},
             "url": "u", "mergedAt": None, "isDraft": False},
        ])
        code, view = self.status()
        self.assertEqual(code, 0)
        self.assertEqual(self.item(view, "alice/x")["stage"], "pr-open")
        self.assertEqual(self.item(view, "alice/x")["holder"], "alice")
        self.assertEqual(self.item(view, "done")["stage"], "merged")
        self.assertEqual([i for i in view["items"] if i["branch"] in ("old", "gone")], [])

    def test_pr_joins_claim_by_branch(self):
        self.take("T1", "b1")
        self.set_prs([{"number": 9, "title": "t", "state": "OPEN", "headRefName": "b1",
                       "author": {"login": "me"}, "url": "u", "mergedAt": None, "isDraft": True}])
        i = self.item(self.status()[1], "b1")
        self.assertEqual(i["stage"], "pr-open")
        self.assertEqual(i["ticket"], "T1")
        self.assertTrue(i["pr"]["draft"])

    def test_heartbeat_without_claim(self):
        self.beat("s9", "T9", "working")
        found = [i for i in self.status()[1]["items"] if i["ticket"] == "T9"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["stage"], "building")
        self.assertEqual(found[0]["flags"], [])  # Not stale: there is no live claim.
        self.beat("s8", "T8", "idle")
        found = [i for i in self.status()[1]["items"] if i["ticket"] == "T8"]
        self.assertEqual(found[0]["stage"], "intake")

    def test_old_heartbeat_without_claim_is_not_stale(self):
        self.beat("s9", "T9", "working", at=ago(hours=2))
        found = [i for i in self.status()[1]["items"] if i["ticket"] == "T9"]
        self.assertNotIn("stale", found[0]["flags"])

    def test_open_pr_with_lower_number_beats_merged(self):
        self.set_prs([pr(10, "fix"), pr(12, "fix", "MERGED", ago(days=1))])
        i = self.item(self.status()[1], "fix")
        self.assertEqual((i["stage"], i["pr"]["number"]), ("pr-open", 10))

    def test_blocked_in_only_old_heartbeat_still_flags(self):
        self.take("T1", "b1")
        self.beat("s1", "T1", "working", "verify BLOCKED: no db", at=ago(hours=2))
        i = self.item(self.status()[1], "b1")
        self.assertIn("blocked", i["flags"])
        self.assertIn("stale", i["flags"])

    def test_blocked_review_without_claim_or_pr_keeps_a_card(self):
        self.review("feat-x", "blocked")
        items = self.status()[1]["items"]
        self.assertEqual([(i["branch"], i["stage"], i["flags"]) for i in items],
                         [("feat-x", "in-review", ["blocked"])])

    def test_blocked_review_after_claim_expired_keeps_a_card(self):
        self.take("T1", "b1", hours="1")
        self.review("b1", "blocked")
        with mock.patch.object(fs.claim, "now", lambda: NOW + datetime.timedelta(hours=2)):
            out = io.StringIO()
            fs.main(["--repo", "o/r"], out=out)
        items = json.loads(out.getvalue())["items"]
        self.assertEqual([i["flags"] for i in items], [["blocked"]])

    def test_old_blocked_review_without_item_dropped(self):
        self.review("feat-x", "blocked", at=ago(days=10))
        self.assertEqual(self.status()[1]["items"], [])

    def test_blocked_session_not_hidden_by_other_session(self):
        self.take("T1", "b1")
        self.beat("a", "T1", "working", "verify BLOCKED: no db", at=ago(hours=2))
        self.beat("b", "T1", "working", "editing", at=ago(minutes=1))
        self.assertIn("blocked", self.item(self.status()[1], "b1")["flags"])

    def test_waiting_flag_on_pr_open_item(self):
        self.take("T1", "b1")
        self.set_prs([pr(9, "b1")])
        self.beat("s1", "T1", "waiting-owner", "approve merge")
        i = self.item(self.status()[1], "b1")
        self.assertEqual(i["stage"], "pr-open")
        self.assertIn("waiting-owner", i["flags"])

    def test_closed_pipe_exits_2_without_traceback(self):
        import subprocess
        for n in range(300):
            self.beat(f"s{n}", f"T{n}", "working", "x" * 60)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.Popen([sys.executable, str(HERE / "foundry_status.py")], env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        proc.stdout.read(10)
        proc.stdout.close()
        err = proc.stderr.read().decode()
        self.assertEqual(proc.wait(timeout=60), 2)
        self.assertNotIn("Traceback", err)
        self.assertNotIn("Exception ignored", err)

    def test_closed_stdout_keeps_exit_code(self):
        import subprocess
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run(["sh", "-c", f'"{sys.executable}" "{HERE / "foundry_status.py"}" >&-'],
                           env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_non_positive_windows_refused(self):
        for flag in ("--blocked-days", "--merged-days", "--stale-minutes"):
            for value in ("-1", "0", "nan", "inf", "1e9"):
                with self.subTest(flag=flag, value=value), mock.patch.object(sys, "stderr", io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        fs.main([flag, value], out=io.StringIO())
                    self.assertEqual(cm.exception.code, 2)

    def test_many_open_prs_all_seen(self):
        self.set_prs([pr(n, f"b{n}") for n in range(150)] + [pr(900, "m", "MERGED", ago(days=1))])
        code, view = self.status()
        self.assertEqual(code, 0, view["blocked_sources"])
        self.assertEqual(sum(1 for i in view["items"] if i["stage"] == "pr-open"), 150)

    def test_open_limit_reached_blocked(self):
        self.set_prs([pr(n, f"b{n}") for n in range(5)])
        with mock.patch.object(fs, "OPEN_LIMIT", 5):
            code, view = self.status()
        self.assertEqual(code, 2)
        self.assertIn("5 open", " ".join(view["blocked_sources"]))

    def test_merged_limit_reached_blocked(self):
        self.set_prs([pr(n, f"m{n}", "MERGED", ago(hours=1)) for n in range(4)])
        with mock.patch.object(fs, "MERGED_LIMIT", 4):
            code, view = self.status()
        self.assertEqual(code, 2)
        self.assertIn("merged since the cutoff", " ".join(view["blocked_sources"]))

    def test_urgent_heartbeat_wins_over_newer(self):
        self.take("T1", "b1")
        self.beat("worker1", "T1", "waiting-owner", "push approval", at=ago(minutes=2))
        self.beat("rev1", "T1", "working", "reviewing", at=ago(minutes=1))
        i = self.item(self.status()[1], "b1")
        self.assertEqual(i["stage"], "waiting-owner")
        self.assertEqual(i["heartbeat"]["sessions"], 2)

    def test_blocked_in_any_fresh_session_flags(self):
        self.take("T1", "b1")
        self.beat("a", "T1", "working", "verify BLOCKED: no db", at=ago(minutes=2))
        self.beat("b", "T1", "working", "editing", at=ago(minutes=1))
        self.assertIn("blocked", self.item(self.status()[1], "b1")["flags"])

    def test_waiting_heartbeat_never_ages_out(self):
        self.take("T1", "b1")
        self.beat("worker1", "T1", "waiting-owner", "push approval", at=ago(hours=3))
        self.beat("rev1", "T1", "working", at=ago(minutes=1))
        i = self.item(self.status()[1], "b1")
        self.assertEqual(i["stage"], "waiting-owner")
        self.assertGreater(i["heartbeat"]["age_s"], 3 * 3600 - 5)

    def test_old_working_heartbeat_does_not_win(self):
        self.take("T1", "b1")
        self.beat("old", "T1", "waiting-review", at=ago(hours=3))
        self.beat("new", "T1", "working", at=ago(minutes=1))
        self.assertEqual(self.item(self.status()[1], "b1")["stage"], "building")

    def test_old_ticketless_waiting_still_has_a_card(self):
        self.beat("s5", "-", "at-prompt", at=ago(hours=2))
        self.assertEqual([i["stage"] for i in self.status()[1]["items"]], ["waiting-owner"])

    def test_same_session_in_two_files_blocked(self):
        (self.overlay / "state" / "heartbeats" / "s1.txt").write_text(f"{ago(minutes=1)} worker T1 working x\n")
        self.beat("s1", "T1", "waiting-owner")
        code, view = self.status()
        self.assertEqual(code, 2)
        self.assertIn("a second file for session s1", " ".join(view["blocked_sources"]))

    @unittest.skipIf(os.geteuid() == 0, "root can write anywhere")
    def test_unwritable_claims_folder_keeps_the_rest(self):
        self.set_prs([pr(5, "x")])
        folder = self.overlay / "state" / "claims"
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        code, view = self.status()
        self.assertEqual(code, 2)
        self.assertIn("claims:", " ".join(view["blocked_sources"]))
        self.assertEqual(self.item(view, "x")["stage"], "pr-open")

    def test_merged_window_asked_of_github(self):
        log = pathlib.Path(self.tmp.name) / "gh-args"
        os.environ["STUB_GH_LOG"] = str(log)
        self.addCleanup(os.environ.pop, "STUB_GH_LOG", None)
        self.status()
        self.assertIn("merged:>=2026-11-20", log.read_text())

    def test_open_pr_beats_merged_on_same_branch(self):
        self.set_prs([pr(12, "fix"), pr(10, "fix", "MERGED", ago(days=1))])
        i = self.item(self.status()[1], "fix")
        self.assertEqual((i["stage"], i["pr"]["number"]), ("pr-open", 12))
        self.set_prs([pr(10, "fix", "MERGED", ago(days=1)), pr(12, "fix")])
        i = self.item(self.status()[1], "fix")
        self.assertEqual((i["stage"], i["pr"]["number"]), ("pr-open", 12))

    def test_bad_review_outcome_listed(self):
        self.take("T1", "b1")
        self.review("b1", "BLOCKED")
        code, view = self.status()
        self.assertEqual(code, 2)
        self.assertIn("outcome 'BLOCKED'", " ".join(view["blocked_sources"]))

    def test_review_blocked_outcome_is_in_review(self):
        self.take("T1", "b1")
        self.review("b1", "blocked")
        self.assertEqual(self.item(self.status()[1], "b1")["stage"], "in-review")

    def test_review_repo_case_joins(self):
        self.take("T1", "b1")
        self.review("b1", "approve", repo="O/R")
        self.assertEqual(self.item(self.status()[1], "b1")["stage"], "ready-to-push")

    def test_review_bad_types_only_drop_that_line(self):
        self.take("T1", "b1")
        with open(self.overlay / "reviews" / "reviews.jsonl", "a") as fh:
            fh.write(json.dumps({"at": 123, "repo": 5, "branch": "b1", "outcome": "approve"}) + "\n")
            fh.write("[1, 2]\n")
        code, view = self.status()
        self.assertEqual(code, 2)
        self.assertEqual(len([s for s in view["blocked_sources"] if s.startswith("reviews:")]), 2)
        self.assertEqual(self.item(view, "b1")["stage"], "claimed")

    def test_claim_without_branch_is_flagged(self):
        self.take("T1", None)
        i = [i for i in self.status()[1]["items"] if i["ticket"] == "T1"][0]
        self.assertIn("no-branch", i["flags"])

    def test_ticketless_session_waiting_on_niko_gets_a_card(self):
        self.beat("s5", "-", "waiting-owner", "needs approval")
        items = self.status()[1]["items"]
        self.assertEqual([i["stage"] for i in items], ["waiting-owner"])
        self.assertEqual(items[0]["holder"], "s5")
        self.beat("s6", "-", "idle")
        self.assertEqual(len(self.status()[1]["items"]), 1)

    def test_heartbeat_folder_missing_blocked(self):
        (self.overlay / "state" / "heartbeats").rmdir()
        code, view = self.status()
        self.assertEqual(code, 2)
        self.assertIn("heartbeats: folder missing", " ".join(view["blocked_sources"]))

    def test_gh_output_not_a_list_blocked(self):
        self.prs.write_text('{"x": 1}')
        code, view = self.status()
        self.assertEqual(code, 2)
        self.assertIn("bad output", " ".join(view["blocked_sources"]))

    def test_sessions_listed_newest_first(self):
        self.beat("old", "-", "idle", at=ago(hours=1))
        self.beat("new", "-", "working")
        view = self.status()[1]
        self.assertEqual([s["session"] for s in view["sessions"]], ["new", "old"])

    def test_expired_claim_dropped(self):
        self.take("T1", "b1", hours="1")
        with mock.patch.object(fs.claim, "now", lambda: NOW + datetime.timedelta(hours=2)):
            out = io.StringIO()
            fs.main(["--repo", "o/r"], out=out)
        self.assertEqual(json.loads(out.getvalue())["items"], [])

    def test_date_only_review_time_accepted(self):
        self.take("T1", "b1")
        self.review("b1", "approve", at="2026-11-20")
        code, view = self.status()
        self.assertEqual(code, 0, view["blocked_sources"])
        self.assertEqual(self.item(view, "b1")["stage"], "ready-to-push")

    def test_bad_sources_are_listed_and_exit_2(self):
        self.take("T1", "b1")
        (self.overlay / "reviews" / "reviews.jsonl").write_text("{not json\n")
        (self.overlay / "state" / "heartbeats" / "bad.log").write_text("hello\n")
        os.environ["STUB_GH_FAIL"] = "1"
        code, view = self.status()
        self.assertEqual(code, 2)
        text = " ".join(view["blocked_sources"])
        for part in ("reviews: line 1", "heartbeats: bad.log", "pull requests o/r"):
            self.assertIn(part, text)
        self.assertEqual(self.item(view, "b1")["stage"], "claimed")

    def test_missing_sources_blocked(self):
        (self.overlay / "reviews" / "reviews.jsonl").unlink()
        code, view = self.status()
        self.assertEqual(code, 2)
        self.assertIn("reviews: file missing", " ".join(view["blocked_sources"]))

    def test_bad_claim_folder_blocked(self):
        (self.overlay / "state" / "claims" / "junk.txt").write_text("x")
        code, view = self.status()
        self.assertEqual(code, 2)
        self.assertIn("claims:", " ".join(view["blocked_sources"]))

    def test_overlay_unset_blocked(self):
        with mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": ""}):
            code, view = self.status()
        self.assertEqual(code, 2)

    def test_unexpected_error_blocked_not_traceback(self):
        with mock.patch.object(fs, "build", side_effect=RuntimeError("boom")):
            code, view = self.status()
        self.assertEqual(code, 2)
        self.assertIn("unexpected RuntimeError: boom", view["blocked_sources"][0])

    def test_no_personal_name_in_script(self):
        text = (HERE / "foundry_status.py").read_text(encoding="utf-8").lower()
        self.assertNotIn("niko", text)

    def status_at(self, moment, *extra):
        with mock.patch.object(fs.claim, "now", lambda: moment):
            out = io.StringIO()
            code = fs.main(["--repo", "o/r", *extra], out=out)
        return code, json.loads(out.getvalue())

    def test_claim_expiring_at_threshold(self):
        self.take("T1", "b1", hours="8")
        for moment, extra, want in (
                (NOW, (), False),
                (NOW + datetime.timedelta(hours=6), (), True),
                (NOW + datetime.timedelta(hours=6, seconds=-1), (), False),
                (NOW + datetime.timedelta(hours=7, minutes=59), (), True),
                (NOW + datetime.timedelta(hours=5), ("--claim-warn-hours", "3"), True),
                (NOW + datetime.timedelta(hours=5, seconds=-1), ("--claim-warn-hours", "3"), False)):
            with self.subTest(moment=moment, extra=extra):
                code, view = self.status_at(moment, *extra)
                self.assertEqual(code, 0, view["blocked_sources"])
                self.assertEqual("claim-expiring" in self.item(view, "b1")["flags"], want)

    def test_claim_expiring_never_on_merged(self):
        self.take("T1", "b1", hours="1")
        self.set_prs([pr(6, "b1", "MERGED", ago(hours=1))])
        i = self.item(self.status()[1], "b1")
        self.assertEqual(i["stage"], "merged")
        self.assertNotIn("claim-expiring", i["flags"])
        self.set_prs([pr(6, "b1")])
        i = self.item(self.status()[1], "b1")
        self.assertEqual(i["stage"], "pr-open")
        self.assertIn("claim-expiring", i["flags"])

    def test_expired_claim_is_not_claim_expiring(self):
        # An expired claim is dropped, as before: the item stays only through its open PR.
        self.take("T1", "b1", hours="1")
        self.set_prs([pr(6, "b1")])
        code, view = self.status_at(NOW + datetime.timedelta(hours=2))
        self.assertEqual(code, 0, view["blocked_sources"])
        i = self.item(view, "b1")
        self.assertNotIn("claim", i)
        self.assertNotIn("claim-expiring", i["flags"])

    def test_new_options_bounded_without_echo(self):
        for flag, values in (("--claim-warn-hours", ("-1", "0", "nan", "inf", "168.01", "x-bad-value")),
                             ("--pool-size", ("0", "-3", "1001", "2.5", "x-bad-value"))):
            for value in values:
                err = io.StringIO()
                with self.subTest(flag=flag, value=value), mock.patch.object(sys, "stderr", err):
                    with self.assertRaises(SystemExit) as cm:
                        fs.main([flag, value], out=io.StringIO())
                    self.assertEqual(cm.exception.code, 2)
                    self.assertIn(flag, err.getvalue())
                    if value not in ("0", "-1"):  # Too short to look for: the usage line holds them.
                        self.assertNotIn(value, err.getvalue())
        for flag, value in (("--claim-warn-hours", "168"), ("--claim-warn-hours", "0.5"),
                            ("--pool-size", "1"), ("--pool-size", "1000")):
            with self.subTest(flag=flag, value=value):
                code, view = self.status(flag, value)
                self.assertEqual(code, 0, view["blocked_sources"])

    def test_pooled_at_threshold(self):
        self.set_prs([pr(1, "p1", updated=ago(hours=1)), pr(2, "p2", updated=ago(hours=5)), pr(3, "p3")])
        code, view = self.status()
        self.assertEqual(code, 0, view["blocked_sources"])
        self.assertEqual(view["pooled"], [{"stage": "pr-open", "count": 3, "oldest_age_s": 5 * 3600}])
        self.assertEqual(self.status("--pool-size", "1000")[1]["pooled"], [])
        self.set_prs([pr(1, "p1"), pr(2, "p2")])
        self.assertEqual(self.status()[1]["pooled"], [])
        self.assertEqual(self.status("--pool-size", "2")[1]["pooled"],
                         [{"stage": "pr-open", "count": 2, "oldest_age_s": None}])
        self.set_prs([pr(1, "p1", updated=ago(minutes=7))])
        self.assertEqual(self.status("--pool-size", "1")[1]["pooled"],
                         [{"stage": "pr-open", "count": 1, "oldest_age_s": 420}])
        self.assertEqual(self.status("--pool-size", "2")[1]["pooled"], [])

    def test_pooled_bad_pr_update_time_changes_only_the_age(self):
        for bad in ("0001-01-01T00:00:00+00:01", "9999-12-31T23:59:59-00:01", "not a date", 12345, None):
            with self.subTest(bad=bad):
                prs = [pr(1, "p1", updated=ago(hours=2)), pr(2, "p2"), pr(3, "p3")]
                self.set_prs(prs)
                code_without, view_without = self.status()
                prs[2]["updatedAt"] = bad
                self.set_prs(prs)
                code, view = self.status()
                self.assertEqual((code, view["items"], view["blocked_sources"]),
                                 (code_without, view_without["items"], view_without["blocked_sources"]))
                self.assertEqual(code, 0, view["blocked_sources"])
                self.assertEqual(view["pooled"], [{"stage": "pr-open", "count": 3, "oldest_age_s": 7200}])
                self.set_prs([{**pr(3, "p3"), "updatedAt": bad}])
                self.assertEqual(self.status("--pool-size", "1")[1]["pooled"],
                                 [{"stage": "pr-open", "count": 1, "oldest_age_s": None}])

    def test_pooled_review_and_waiting_stages(self):
        for n in range(3):
            self.take(f"T{n}", f"b{n}")
            self.review(f"b{n}", "approve", at=ago(minutes=10 * (n + 1)))
        for n in range(3, 5):
            self.take(f"T{n}", f"b{n}")
            self.beat(f"s{n}", f"T{n}", "waiting-owner", at=ago(minutes=n))
        for n in range(5, 7):
            self.take(f"T{n}", f"b{n}")
            self.review(f"b{n}", "changes", at=ago(minutes=10 * n))
        self.take("T9", "b9")
        self.beat("s9", "T9", "working")
        view = self.status("--pool-size", "2")[1]
        self.assertEqual(view["pooled"], [{"stage": "in-review", "count": 2, "oldest_age_s": 3600},
                                          {"stage": "waiting-owner", "count": 2, "oldest_age_s": 240},
                                          {"stage": "ready-to-push", "count": 3, "oldest_age_s": 1800}])
        self.assertEqual([p["stage"] for p in self.status()[1]["pooled"]], ["ready-to-push"])
        self.assertNotIn("building", [p["stage"] for p in self.status("--pool-size", "1")[1]["pooled"]])

    def test_pooled_present_when_blocked(self):
        with mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": ""}):
            self.assertEqual(self.status()[1]["pooled"], [])
        with mock.patch.object(fs, "build", side_effect=RuntimeError("boom")):
            self.assertEqual(self.status()[1]["pooled"], [])

    def test_stage_order_newest_stage_first(self):
        self.take("T1", "b1")
        self.take("T2", "b2")
        self.beat("s2", "T2", "waiting-owner")
        stages = [i["stage"] for i in self.status()[1]["items"]]
        self.assertEqual(stages, ["waiting-owner", "claimed"])


if __name__ == "__main__":
    unittest.main()
