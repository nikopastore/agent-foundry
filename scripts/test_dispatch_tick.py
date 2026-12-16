"""Tests for scripts/dispatch_tick.py."""
import datetime
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import claim  # noqa: E402
import dispatch_tick as dt  # noqa: E402
import review_log as rl  # noqa: E402

REPO = "acme/shop"


class DispatchTickTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.overlay = pathlib.Path(self.tmp.name) / "overlay"
        (self.overlay / "state" / "claims").mkdir(parents=True)
        (self.overlay / "state" / "heartbeats").mkdir(parents=True)
        (self.overlay / "reviews").mkdir(parents=True)
        (self.overlay / "reviews" / "reviews.jsonl").write_text("", encoding="utf-8")
        env = mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": str(self.overlay)})
        env.start()
        self.addCleanup(env.stop)

    def _hb(self, sid, role, ticket, state, action="working", at=None):
        stamp = at or claim.stamp(claim.now())
        (self.overlay / "state" / "heartbeats" / f"{sid}.hb").write_text(
            f"{stamp} {role} {ticket} {state} {action}\n", encoding="utf-8"
        )

    def _mock_gh(self, open_prs=None, merged_prs=None, issues=None):
        def fake_gh(args, label, blocked):
            if args[:2] == ["pr", "list"] and "open" in args:
                return list(open_prs or [])
            if args[:2] == ["pr", "list"] and "merged" in args:
                return list(merged_prs or [])
            if args[:2] == ["issue", "list"]:
                return list(issues or [])
            raise AssertionError(args)
        return mock.patch.object(dt, "gh_json", side_effect=fake_gh)

    def test_cleanup_merged_pr_and_expired_claim(self):
        claim.main(["take", "--repo", REPO, "--ticket", "GH-10", "--path", "a.ts",
                    "--holder", "w1@h:1", "--branch", "feat/gh-10"], io.StringIO())
        claim.main(["take", "--repo", REPO, "--ticket", "GH-11", "--path", "b.ts",
                    "--holder", "w2@h:2", "--branch", "feat/gh-11"], io.StringIO())
        # Force GH-11 claim expiry into the past.
        cfile = claim.claim_file(claim.claims_dir(), REPO, "GH-11")
        data = json.loads(cfile.read_text(encoding="utf-8"))
        data["expires_at"] = "2020-01-01T00:00:00Z"
        cfile.write_text(json.dumps(data), encoding="utf-8")

        merged = [{"number": 50, "headRefName": "feat/gh-10", "state": "MERGED"}]
        out = io.StringIO()
        with self._mock_gh(merged_prs=merged):
            code = dt.main(["--repo", REPO, "--json"], out)
        self.assertEqual(code, 0, out.getvalue())
        plan = json.loads(out.getvalue())
        reasons = {c["ticket"]: c["reason"] for c in plan["actions"]["cleanup"]}
        self.assertEqual(reasons, {"GH-10": "pr-merged", "GH-11": "claim-expired"})
        self.assertEqual(plan["capacity"]["active_workers"], 0)

    def test_heal_pr_prioritizes_dirty_and_pauses_new_tickets(self):
        prs = [
            {"number": 2, "title": "Fix bug", "headRefName": "fix/2", "headRefOid": "a" * 40,
             "author": {"login": "bot"}, "url": "https://x/2", "isDraft": False,
             "mergeStateStatus": "CLEAN", "reviewDecision": "APPROVED",
             "statusCheckRollup": [{"conclusion": "FAILURE"}], "labels": []},
            {"number": 3, "title": "Add feat", "headRefName": "feat/3", "headRefOid": "b" * 40,
             "author": {"login": "bot"}, "url": "https://x/3", "isDraft": False,
             "mergeStateStatus": "DIRTY", "reviewDecision": "CHANGES_REQUESTED",
             "statusCheckRollup": [], "labels": []},
        ]
        issues = [{"number": 99, "title": "Ready task", "url": "https://x/99", "labels": []}]
        out = io.StringIO()
        with self._mock_gh(open_prs=prs, issues=issues):
            code = dt.main(["--repo", REPO, "--json"], out)
        self.assertEqual(code, 0, out.getvalue())
        plan = json.loads(out.getvalue())
        heals = plan["actions"]["heal_pr"]
        self.assertEqual([h["pr_number"] for h in heals], [3, 2])
        self.assertEqual(heals[0]["reasons"], ["dirty", "changes-requested"])
        self.assertEqual(heals[1]["reasons"], ["failing-ci"])
        for item in heals:
            self.assertNotIn("effort", item["routing"])
        self.assertEqual(dt.route.hint("T1", repair=True)["status"], "reassess")
        for tier, one_way in [("T3", False), ("T1", True), (None, False)]:
            self.assertEqual(dt.route.hint(tier, one_way, repair=True)["status"], "manual")
        self.assertEqual(plan["actions"]["start_ticket"], [])
        self.assertTrue(any("DIRTY" in p for p in plan["paused_reasons"]))

    def test_critical_heal_stays_manual(self):
        for label in ("T3", "one-way"):
            pr = dict(number=5, title="Routine", headRefName="fix/5", headRefOid="c" * 40,
                      author={"login": "bot"}, mergeStateStatus="DIRTY", reviewDecision="",
                      statusCheckRollup=[], labels=[{"name": label}])
            out = io.StringIO()
            with self._mock_gh(open_prs=[pr]):
                self.assertEqual(dt.main(["--repo", REPO, "--json"], out), 0)
            heal = json.loads(out.getvalue())["actions"]["heal_pr"]
            self.assertEqual(heal[0]["routing"]["status"], "manual")

    def test_exclude_author_never_heals_and_routes_to_external_review(self):
        sha_reviewed = "c" * 40
        sha_unreviewed = "d" * 40
        rl.main(["add", "--repo", REPO, "--branch", "teammate/done", "--sha", sha_reviewed,
                 "--tier", "T2", "--round", "1", "--author-family", "unknown",
                 "--reviewer-family", "two", "--saw", "diff", "--blocker", "0",
                 "--major", "0", "--minor", "0", "--scope", "as_asked", "--outcome", "approve"],
                io.StringIO())
        prs = [
            {"number": 7, "title": "Teammate PR 1", "headRefName": "teammate/done", "headRefOid": sha_reviewed,
             "author": {"login": "teammate"}, "url": "https://x/7", "isDraft": False,
             "mergeStateStatus": "DIRTY", "reviewDecision": "", "statusCheckRollup": [{"conclusion": "FAILURE"}],
             "labels": []},
            {"number": 8, "title": "Teammate PR 2", "headRefName": "teammate/new", "headRefOid": sha_unreviewed,
             "author": {"login": "Teammate"}, "url": "https://x/8", "isDraft": False,
             "mergeStateStatus": "DIRTY", "reviewDecision": "", "statusCheckRollup": [], "labels": []},
        ]
        out = io.StringIO()
        with self._mock_gh(open_prs=prs):
            code = dt.main(["--repo", REPO, "--exclude-author", "teammate", "--json"], out)
        self.assertEqual(code, 0, out.getvalue())
        plan = json.loads(out.getvalue())
        self.assertEqual(plan["actions"]["heal_pr"], [])
        ext = plan["actions"]["external_pr_review"]
        self.assertEqual([e["pr_number"] for e in ext], [8])
        self.assertEqual(plan["paused_reasons"], [])

    def test_start_ticket_respects_wip_caps_labels_priority_and_t3_gate(self):
        fake_tok = "ghp_" + "X" * 38
        claim.main(["take", "--repo", REPO, "--ticket", "GH-10", "--path", "a.ts",
                    "--holder", "w1@h:1", "--branch", "feat/10"], io.StringIO())
        self._hb("w1", "worker", "GH-10", "working")
        prs = [
            {"number": 10, "title": "Working on #10", "headRefName": "feat/10", "headRefOid": "e" * 40,
             "author": {"login": "bot"}, "url": "https://x/10", "isDraft": False,
             "mergeStateStatus": "CLEAN", "reviewDecision": "APPROVED", "statusCheckRollup": [], "labels": []},
        ]
        issues = [
            {"number": 10, "title": "Already active", "url": "https://x/10", "labels": [{"name": "ready"}]},
            {"number": 11, "title": "Blocked issue", "url": "https://x/11",
             "labels": [{"name": "ready"}, {"name": "blocked"}]},
            {"number": 12, "title": "Migration T3", "url": "https://x/12",
             "labels": [{"name": "ready"}, {"name": "T3"}]},
            {"number": 13, "title": "Low priority", "url": "https://x/13", "labels": [{"name": "ready"}]},
            {"number": 14, "title": f"Urgent leak {fake_tok}", "url": "https://x/14",
             "labels": [{"name": "ready"}, {"name": "P0"}]},
            {"number": 15, "title": "Not labeled ready", "url": "https://x/15", "labels": [{"name": "P0"}]},
            {"number": 16, "title": "High bug", "url": "https://x/16",
             "labels": [{"name": "ready"}, {"name": "bug"}]},
        ]
        out = io.StringIO()
        with self._mock_gh(open_prs=prs, issues=issues):
            code = dt.main(["--repo", REPO, "--max-open-prs", "3", "--max-workers", "3",
                            "--ready-label", "ready", "--json"], out)
        self.assertEqual(code, 0, out.getvalue())
        plan = json.loads(out.getvalue())
        starts = plan["actions"]["start_ticket"]
        self.assertEqual([s["issue_number"] for s in starts], [14, 16])
        self.assertEqual(starts[0]["routing"]["status"], "provisional")
        self.assertEqual(starts[0]["routing"]["effort"], "low")
        self.assertNotIn(fake_tok, json.dumps(plan))
        self.assertIn("[REDACTED:github-token]", starts[0]["title"])
        self.assertEqual([n["issue_number"] for n in plan["actions"]["needs_owner_spec"]], [12])

    def test_escalates_waiting_owner_stale_and_review_round_cap(self):
        claim.main(["take", "--repo", REPO, "--ticket", "GH-20", "--path", "x.ts",
                    "--holder", "w1@h:1", "--branch", "feat/20"], io.StringIO())
        old = claim.stamp(claim.now() - datetime.timedelta(minutes=60))
        self._hb("w1", "worker", "GH-20", "waiting-owner", "need decision", at=old)
        rl.main(["add", "--repo", REPO, "--branch", "feat/20", "--sha", "f" * 40,
                 "--tier", "T2", "--round", "2", "--author-family", "one",
                 "--reviewer-family", "two", "--saw", "diff", "--blocker", "0",
                 "--major", "1", "--minor", "0", "--scope", "as_asked", "--outcome", "changes"],
                io.StringIO())
        prs = [
            {"number": 20, "title": "Stuck PR", "headRefName": "feat/20", "headRefOid": "f" * 40,
             "author": {"login": "bot"}, "url": "https://x/20", "isDraft": False,
             "mergeStateStatus": "CLEAN", "reviewDecision": "CHANGES_REQUESTED",
             "statusCheckRollup": [], "labels": []},
        ]
        out = io.StringIO()
        with self._mock_gh(open_prs=prs):
            code = dt.main(["--repo", REPO, "--max-review-rounds", "2", "--json"], out)
        self.assertEqual(code, 0, out.getvalue())
        plan = json.loads(out.getvalue())
        self.assertEqual(plan["actions"]["heal_pr"], [])
        reasons = {e["reason"] for e in plan["actions"]["escalate"]}
        self.assertEqual(reasons, {"review-round-cap", "waiting-owner", "stale"})

    def test_blocked_source_fails_closed_on_start_ticket_and_exits_two(self):
        def failing_gh(args, label, blocked):
            if args[:2] == ["issue", "list"]:
                blocked.append(f"{label}: timeout")
                return None
            return []

        out = io.StringIO()
        with mock.patch.object(dt, "gh_json", side_effect=failing_gh):
            code = dt.main(["--repo", REPO, "--json"], out)
        self.assertEqual(code, 2)
        plan = json.loads(out.getvalue())
        self.assertEqual(plan["actions"]["start_ticket"], [])
        self.assertTrue(plan["blocked_sources"])

    def test_refuses_bad_args(self):
        with mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(dt.main(["--repo", REPO, "--max-open-prs", "0"]), 1)
            self.assertEqual(dt.main(["--repo", "badrepo"]), 1)
            self.assertEqual(dt.main([]), 1)


if __name__ == "__main__":
    unittest.main()
