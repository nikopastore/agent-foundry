"""Tests for scripts/preflight.py. Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts/test_preflight.py

Each test builds a bare "origin" and a clone. The clone's origin URL is a GitHub URL that
git rewrites (insteadOf) to the local bare repository. A stub `gh` on PATH prints the open
pull requests from a JSON file.
"""
import io
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import preflight  # noqa: E402

GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
GIT_ENV.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
URL = "https://github.com/o/r.git"

STUB = """#!/usr/bin/env python3
import json, os, sys, time
if os.environ.get("STUB_GH_SLEEP"):
    time.sleep(float(os.environ["STUB_GH_SLEEP"]))
if os.environ.get("STUB_GH_FAIL"):
    print("gh: auth required", file=sys.stderr)
    sys.exit(4)
raw = open(os.environ["STUB_GH_PRS"]).read()
args = sys.argv[1:]
if args[:2] == ["pr", "list"]:
    try:
        prs = json.loads(raw)
    except ValueError:
        print(raw)
        sys.exit(0)
    if not isinstance(prs, list):
        print(raw)
        sys.exit(0)
    out = []
    for pr in prs:
        pr = dict(pr)
        files = pr.pop("files", None)
        if files is not None and "changedFiles" not in pr:
            pr["changedFiles"] = len(files)
        out.append(pr)
    print(json.dumps(out))
elif args[0] == "api":
    number = int(args[2].split("/")[4])
    pr = next(p for p in json.loads(raw) if p["number"] == number)
    for name, prev in pr["files"]:
        print(json.dumps({"f": name, "p": prev}))
else:
    sys.exit(9)
"""


def pr(number, branch, files, draft=False, login="alice", fork=False):
    return {"number": number, "author": {"login": login}, "headRefName": branch, "isDraft": draft,
            "isCrossRepository": fork, "files": [f if isinstance(f, list) else [f, ""] for f in files]}


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, check=True,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout


class PreflightTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.origin = root / "origin.git"
        self.seed = root / "seed"
        self.clone = root / "clone"
        git(root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(root, "init", "-q", "-b", "main", str(self.seed))
        for rel in ("src/pay/a.py", "src/other/b.py", "docs/c.md"):
            p = self.seed / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(rel + "\n")
        git(self.seed, "add", ".")
        git(self.seed, "commit", "-q", "-m", "seed")
        git(self.seed, "remote", "add", "origin", str(self.origin))
        git(self.seed, "push", "-q", "origin", "main")
        git(root, "clone", "-q", str(self.origin), str(self.clone))
        git(self.clone, "remote", "set-url", "origin", URL)
        git(self.clone, "config", f"url.{self.origin}.insteadOf", URL)

        self.home = root / "home"
        self.home.mkdir()
        self.set_redirect(self.origin)
        self.overlay = overlay = root / "overlay"
        (overlay / "state" / "claims").mkdir(parents=True)
        bindir = root / "bin"
        bindir.mkdir()
        gh = bindir / "gh"
        gh.write_text(STUB)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        self.prs = root / "prs.json"
        self.set_prs([])
        env = mock.patch.dict(os.environ, {
            "FOUNDRY_OVERLAY": str(overlay), "STUB_GH_PRS": str(self.prs), "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("STUB_GH_FAIL", None)
        # Preflight fetches from github_url(repo) with no user config, so point it at the test origin.
        self.github = {"o/r": str(self.origin)}
        url = mock.patch.object(preflight, "github_url",
                                lambda repo: self.github.get(repo, f"{self.tmp.name}/no-such-{repo.replace('/', '_')}"))
        url.start()
        self.addCleanup(url.stop)

    def set_redirect(self, target):
        # preflight drops GIT_* variables, so its git reads this file as the global config.
        (self.home / ".gitconfig").write_text(f'[url "{target}"]\n\tinsteadOf = {URL}\n')

    @property
    def mirror(self):
        return self.overlay / "state" / "mirrors" / "o" / "r.git"

    def set_prs(self, prs):
        self.prs.write_text(json.dumps(prs))

    def push_branch(self, name, rel, base="main"):
        git(self.seed, "checkout", "-q", "-b", name, base)
        (self.seed / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.seed / rel).write_text("changed " + name + "\n")
        git(self.seed, "add", ".")
        git(self.seed, "commit", "-q", "-m", name)
        git(self.seed, "push", "-q", "origin", name)
        git(self.seed, "checkout", "-q", "main")

    def run_pf(self, *paths, extra=()):
        args = ["--repo-dir", str(self.clone)]
        for p in paths:
            args += ["--path", p]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            code = preflight.main(args + list(extra), out=out)
        return code, out.getvalue(), err.getvalue()

    def test_clear(self):
        code, out, err = self.run_pf("src/pay")
        self.assertEqual(code, 0, err)
        self.assertIn("preflight: o/r paths src/pay", out)
        self.assertIn("clear", out)

    def test_open_pr_overlap_conflicts(self):
        self.set_prs([pr(7, "alice/x", ["src/pay/a.py"], draft=True)])
        code, out, _ = self.run_pf("src/pay")
        self.assertEqual(code, 1)
        self.assertIn("pr #7 draft by alice on alice/x: src/pay/a.py", out)

    def test_open_pr_elsewhere_is_clear(self):
        self.set_prs([pr(7, "alice/x", ["docs/c.md"])])
        self.assertEqual(self.run_pf("src/pay")[0], 0)

    def test_own_pr_branch_skipped(self):
        self.set_prs([pr(8, "mine", ["src/pay/a.py"], login="me")])
        self.assertEqual(self.run_pf("src/pay", extra=["--branch", "mine"])[0], 0)

    def test_recent_branch_overlap_conflicts(self):
        self.push_branch("alice/fix", "src/pay/a.py")
        code, out, _ = self.run_pf("src")
        self.assertEqual(code, 1)
        self.assertIn("branch origin/alice/fix: src/pay/a.py", out)

    def test_own_branch_skipped(self):
        self.push_branch("mine", "src/pay/a.py")
        self.assertEqual(self.run_pf("src/pay", extra=["--branch", "mine"])[0], 0)

    def test_branch_elsewhere_is_clear(self):
        self.push_branch("docs-fix", "docs/c.md")
        self.assertEqual(self.run_pf("src/pay")[0], 0)

    def test_old_branch_outside_window_ignored(self):
        self.push_branch("old", "src/pay/a.py")
        future = 30 * 86400
        with mock.patch.object(preflight.time, "time", lambda: 2_000_000_000 + future):
            self.assertEqual(self.run_pf("src/pay", extra=["--days", "1"])[0], 0)

    def test_claim_overlap_conflicts(self):
        import claim
        out = io.StringIO()
        self.assertEqual(claim.main(["take", "--repo", "o/r", "--ticket", "T1", "--holder", "a@h:1",
                                     "--path", "src/pay"], out=out), 0)
        code, text, _ = self.run_pf("src/pay/a.py", extra=["--holder", "b@h:2"])
        self.assertEqual(code, 1)
        self.assertIn("claim T1 held by a@h:1", text)
        self.assertEqual(self.run_pf("src/pay/a.py", extra=["--holder", "a@h:1"])[0], 0)

    def test_gh_failure_blocked(self):
        os.environ["STUB_GH_FAIL"] = "1"
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("gh pr list failed", err)

    def test_gh_bad_json_blocked(self):
        self.prs.write_text('{"not": "a list"}')
        self.assertEqual(self.run_pf("src/pay")[0], 2)

    def test_gh_bad_entry_blocked(self):
        self.set_prs([{"number": 1}])
        self.assertEqual(self.run_pf("src/pay")[0], 2)

    def test_pr_limit_reached_blocked(self):
        self.set_prs([pr(i, f"b{i}", []) for i in range(preflight.PR_LIMIT)])
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("limit", err)

    def test_not_github_blocked(self):
        git(self.clone, "remote", "set-url", "origin", "https://gitlab.com/o/r.git")
        self.assertEqual(self.run_pf("src/pay")[0], 2)

    def test_clone_failure_blocked(self):
        self.github["o/r"] = f"{self.origin}-missing"
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("git clone failed", err)
        self.assertFalse(self.mirror.exists())

    def test_fetch_failure_blocked(self):
        self.assertEqual(self.run_pf("src/pay")[0], 0)
        moved = pathlib.Path(f"{self.origin}-moved")
        self.origin.rename(moved)
        try:
            code, _, err = self.run_pf("src/pay")
        finally:
            moved.rename(self.origin)
        self.assertEqual(code, 2)
        self.assertIn("git fetch failed", err)

    def test_overlay_unset_blocked(self):
        with mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": ""}):
            self.assertEqual(self.run_pf("src/pay")[0], 2)

    def test_bad_path_blocked(self):
        self.assertEqual(self.run_pf("../x")[0], 2)

    def test_recent_main_commits_reported(self):
        (self.seed / "src/pay/a.py").write_text("direct\n")
        git(self.seed, "commit", "-q", "-am", "direct to main")
        git(self.seed, "push", "-q", "origin", "main")
        code, out, _ = self.run_pf("src/pay")
        self.assertEqual(code, 0)
        self.assertIn("info: on main", out)
        self.assertIn("direct to main", out)

    def test_bracket_names_in_pr_conflict(self):
        self.set_prs([pr(9, "alice/route", ["app/[id]/page.tsx"])])
        code, out, _ = self.run_pf("app")
        self.assertEqual(code, 1)
        self.assertIn("app/[id]/page.tsx", out)

    def test_bracket_names_in_branch_conflict(self):
        self.push_branch("alice/tabs", "app/(tabs)/[id].tsx")
        code, out, _ = self.run_pf("app")
        self.assertEqual(code, 1)
        self.assertIn("app/(tabs)/[id].tsx", out)

    def test_names_with_glob_characters_conflict(self):
        self.set_prs([pr(15, "odd", ["src/pay/what?.py", "src/pay/a*.py", "src/pay/b\\c.py"])])
        code, out, _ = self.run_pf("src/pay")
        self.assertEqual(code, 1)
        for name in ("what?.py", "a*.py", "b\\c.py"):
            self.assertIn(name, out)

    def test_branch_with_glob_character_name_conflicts(self):
        self.push_branch("odd-branch", "src/pay/odd?.py")
        code, out, _ = self.run_pf("src/pay")
        self.assertEqual(code, 1)
        self.assertIn("src/pay/odd?.py", out)

    def test_upper_case_origin_url_matches_claim(self):
        import claim
        upper = "https://github.com/O/R.git"
        git(self.clone, "remote", "set-url", "origin", upper)
        git(self.clone, "config", f"url.{self.origin}.insteadOf", upper)
        self.assertEqual(claim.main(["take", "--repo", "o/r", "--ticket", "T1", "--holder", "a@h:1",
                                     "--path", "src"], out=io.StringIO()), 0)
        code, out, _ = self.run_pf("src", extra=["--holder", "b@h:2"])
        self.assertEqual(code, 1)
        self.assertIn("claim T1", out)

    def test_branch_that_moves_a_file_away_conflicts(self):
        git(self.seed, "checkout", "-q", "-b", "mover", "main")
        git(self.seed, "mv", "src/pay/a.py", "docs/a.py")
        git(self.seed, "commit", "-q", "-m", "move")
        git(self.seed, "push", "-q", "origin", "mover")
        git(self.seed, "checkout", "-q", "main")
        code, out, _ = self.run_pf("src/pay")
        self.assertEqual(code, 1)
        self.assertIn("branch origin/mover: src/pay/a.py", out)

    def test_pr_that_moves_a_file_away_conflicts(self):
        self.set_prs([pr(10, "alice/move", [["docs/a.py", "src/pay/a.py"]])])
        code, out, _ = self.run_pf("src/pay")
        self.assertEqual(code, 1)
        self.assertIn("src/pay/a.py", out)

    def test_pr_file_count_mismatch_blocked(self):
        entry = pr(11, "big", ["docs/c.md"] * 100)
        entry["changedFiles"] = 150
        self.set_prs([entry])
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("150 files but 100", err)

    def test_fork_pr_with_my_branch_name_not_skipped(self):
        self.set_prs([pr(12, "mine", ["src/pay/a.py"], fork=True)])
        self.assertEqual(self.run_pf("src/pay", extra=["--branch", "mine"])[0], 1)

    def test_each_conflict_listed(self):
        self.set_prs([pr(13, "a", ["src/pay/a.py"]), pr(14, "b", ["src/pay/a.py"])])
        self.push_branch("c", "src/pay/a.py")
        code, out, _ = self.run_pf("src/pay")
        self.assertEqual(code, 1)
        for marker in ("pr #13", "pr #14", "branch origin/c"):
            self.assertIn(marker, out)
        self.assertIn("3 conflicts", out)

    def test_claim_in_other_case_conflicts(self):
        import claim
        self.assertEqual(claim.main(["take", "--repo", "O/R", "--ticket", "T1", "--holder", "a@h:1",
                                     "--path", "src"], out=io.StringIO()), 0)
        self.assertEqual(self.run_pf("src", extra=["--holder", "b@h:2"])[0], 1)

    def test_branch_without_merge_base_blocked(self):
        git(self.seed, "checkout", "-q", "--orphan", "orphan")
        git(self.seed, "commit", "-q", "-m", "orphan")
        git(self.seed, "push", "-q", "origin", "orphan")
        git(self.seed, "checkout", "-q", "-f", "main")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("git merge-base failed", err)

    def test_gh_timeout_blocked(self):
        with mock.patch.dict(os.environ, {"STUB_GH_SLEEP": "5", "PREFLIGHT_TIMEOUT": "1"}):
            code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("timed out", err)

    def test_unexpected_error_is_blocked_without_traceback(self):
        with mock.patch.object(preflight, "check_prs", side_effect=RuntimeError("boom")):
            code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("BLOCKED: unexpected RuntimeError: boom", err)
        self.assertNotIn("Traceback", err)

    def test_single_branch_clone_still_sees_branches(self):
        self.push_branch("alice/fix", "src/pay/a.py")
        single = pathlib.Path(self.tmp.name) / "single"
        git(pathlib.Path(self.tmp.name), "clone", "-q", "--single-branch", "-b", "main",
            str(self.origin), str(single))
        git(single, "remote", "set-url", "origin", URL)
        git(single, "config", f"url.{self.origin}.insteadOf", URL)
        self.clone = single
        code, out, _ = self.run_pf("src/pay")
        self.assertEqual(code, 1)
        self.assertIn("branch origin/alice/fix: src/pay/a.py", out)

    def test_shallow_checkout_still_sees_branches(self):
        self.push_branch("alice/fix", "src/pay/a.py")
        shallow = pathlib.Path(self.tmp.name) / "shallow"
        git(pathlib.Path(self.tmp.name), "clone", "-q", "--depth", "1", f"file://{self.origin}", str(shallow))
        git(shallow, "remote", "set-url", "origin", URL)
        git(shallow, "config", f"url.file://{self.origin}.insteadOf", URL)
        self.clone = shallow
        code, out, err = self.run_pf("src/pay")
        self.assertEqual(code, 1, err)
        self.assertIn("branch origin/alice/fix: src/pay/a.py", out)

    def test_local_refs_named_like_origin_do_not_hide_work(self):
        self.push_branch("alice/fix", "src/pay/a.py")
        git(self.clone, "fetch", "-q", "origin")
        cases = (
            ("branch", "origin/main", "origin/alice/fix"),
            ("tag", "origin/main", "origin/alice/fix"),
            ("branch", "origin/alice/fix", "refs/remotes/origin/main"),
        )
        for kind, name, target in cases:
            with self.subTest(kind=kind, name=name):
                git(self.clone, kind, name, target)
                try:
                    code, out, err = self.run_pf("src/pay")
                    self.assertEqual(code, 1, err)
                    self.assertIn("branch origin/alice/fix: src/pay/a.py", out)
                finally:
                    git(self.clone, kind, "-d" if kind == "tag" else "-D", name)

    def test_origin_without_readable_default_gives_a_reason(self):
        # Was test_origin_without_main_gives_a_reason: a trunk default is now read, not BLOCKED
        # (see the trunk tests). An origin whose HEAD names no branch still gives a reason.
        git(self.origin, "branch", "trunk", "main")
        git(self.origin, "symbolic-ref", "HEAD", "refs/heads/ghost")
        git(self.origin, "branch", "-D", "main")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("cannot read the default branch", err)
        # A local branch named origin/main must not count as the remote main.
        git(self.clone, "branch", "origin/main", "HEAD")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("cannot read the default branch", err)

    # Default branch read from the remote's HEAD.

    def make_trunk(self, keep_main=False):
        """Make trunk the origin's default branch. Without keep_main, origin has no main."""
        git(self.seed, "checkout", "-q", "-b", "trunk", "main")
        git(self.seed, "push", "-q", "origin", "trunk")
        git(self.origin, "symbolic-ref", "HEAD", "refs/heads/trunk")
        if not keep_main:
            git(self.origin, "branch", "-D", "main")

    def commit_on(self, branch, rel, msg):
        git(self.seed, "checkout", "-q", branch)
        (self.seed / rel).write_text(msg + "\n")
        git(self.seed, "commit", "-q", "-am", msg)
        git(self.seed, "push", "-q", "origin", branch)

    def test_trunk_default_without_main_is_clear(self):
        self.make_trunk()
        self.commit_on("trunk", "src/pay/a.py", "direct to trunk")
        self.push_branch("docs-fix", "docs/c.md", base="trunk")
        code, out, err = self.run_pf("src/pay")
        self.assertEqual(code, 0, err)
        self.assertIn("clear", out)
        self.assertIn("info: on trunk in the last", out)
        self.assertIn("direct to trunk", out)
        self.assertNotIn("on main", out)

    def test_trunk_default_branch_conflict(self):
        self.make_trunk()
        self.push_branch("alice/fix", "src/pay/a.py", base="trunk")
        code, out, err = self.run_pf("src/pay")
        self.assertEqual(code, 1, err)
        self.assertIn("branch origin/alice/fix: src/pay/a.py", out)
        self.assertNotIn("origin/trunk", out)
        self.assertEqual(self.run_pf("src/pay", extra=["--branch", "alice/fix"])[0], 0)

    def test_branch_diff_taken_against_default_not_main(self):
        # main is stale; trunk (the default) has moved on and touches src/pay. A branch cut
        # from trunk that only edits docs is clear against trunk. Against main it would
        # conflict, and trunk itself would show up as a conflicting branch.
        self.make_trunk(keep_main=True)
        self.commit_on("trunk", "src/pay/a.py", "trunk work")
        self.push_branch("docs-fix", "docs/c.md", base="trunk")
        code, out, err = self.run_pf("src/pay")
        self.assertEqual(code, 0, out + err)
        code, out, err = self.run_pf("docs")
        self.assertEqual(code, 1, err)
        self.assertIn("branch origin/docs-fix: docs/c.md", out)

    def test_branch_named_main_is_checked_when_not_default(self):
        # trunk is the default; a branch that happens to be named main is ordinary work.
        self.make_trunk(keep_main=True)
        self.commit_on("main", "src/pay/a.py", "work on main")
        code, out, err = self.run_pf("src/pay")
        self.assertEqual(code, 1, err)
        self.assertIn("branch origin/main: src/pay/a.py", out)

    def test_detached_remote_head_blocked(self):
        sha = git(self.origin, "rev-parse", "refs/heads/main").strip()
        git(self.origin, "update-ref", "--no-deref", "HEAD", sha)
        code, out, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("not a symbolic ref", err)
        self.assertNotIn("clear", out)

    def test_remote_head_to_missing_branch_blocked(self):
        git(self.origin, "symbolic-ref", "HEAD", "refs/heads/ghost")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("cannot read the default branch", err)

    def fake_ls_remote(self, answer):
        real = preflight.run
        def spy(args, cwd, what, extra_env=None):
            if "ls-remote" in args:
                return answer
            return real(args, cwd, what, extra_env)
        return mock.patch.object(preflight, "run", spy)

    def test_bad_ls_remote_answers_blocked(self):
        sha = git(self.origin, "rev-parse", "refs/heads/main").strip()
        cases = {
            "no symref": f"{sha}\tHEAD\n",
            "empty": "",
            "two symrefs": f"ref: refs/heads/main\tHEAD\nref: refs/heads/main\tHEAD\n{sha}\tHEAD\n",
            "two different": f"ref: refs/heads/main\tHEAD\nref: refs/heads/other\trefs/heads/HEAD\n",
            "not fetched": f"ref: refs/heads/ghost\tHEAD\n{sha}\tHEAD\n",
            "dot dot": "ref: refs/heads/a..b\tHEAD\n",
            "leading dash": "ref: refs/heads/-main\tHEAD\n",
            "control char": "ref: refs/heads/ma\x01in\tHEAD\n",
            "space": "ref: refs/heads/ma in\tHEAD\n",
            "lock": "ref: refs/heads/main.lock\tHEAD\n",
            "too long": "ref: refs/heads/" + "m" * (preflight.REF_MAX + 1) + "\tHEAD\n",
            "empty name": "ref: refs/heads/\tHEAD\n",
            "tag": "ref: refs/tags/main\tHEAD\n",
            "not refs/heads": "ref: main\tHEAD\n",
            "other target": "ref: refs/heads/main\trefs/heads/HEAD\n",
            "trailing junk": "ref: refs/heads/main\tHEAD extra\n",
            "no tab": "ref: refs/heads/main HEAD\n",
            "named HEAD": "ref: refs/heads/HEAD\tHEAD\n",
        }
        reasons = {"no symref": "not a symbolic ref", "empty": "not a symbolic ref",
                   "two symrefs": "2 symbolic refs", "two different": "2 symbolic refs",
                   "not fetched": "not among the fetched branches"}
        for label, answer in cases.items():
            with self.subTest(label), self.fake_ls_remote(answer):
                code, out, err = self.run_pf("src/pay")
                self.assertEqual(code, 2, out + err)
                self.assertIn(reasons.get(label, "bad answer"), err)
                self.assertNotIn("clear", out)

    def test_valid_branch_rules(self):
        good = ("main", "trunk", "develop", "release/2026-11", "a.b", "a-b_c", "\u00e9t\u00e9", "@",
                "a@b", "x\u2028y", "/".join(["a" * 200] * 10), "m" * preflight.REF_MAX)
        bad = ("", "a..b", "a b", "ma\x01in", "ma\x7fin", "a~1", "a^", "a:b",
               "a?", "a*", "a[b", "a\\b", "a@{1}", "main.", "main.lock", "a/b.lock",
               ".main", "a/.b", "a//b", "/a", "a/")
        for name in good:
            with self.subTest(good=name[:40]):
                self.assertTrue(preflight.valid_branch(name))
        for name in bad + ("HEAD", "-main", "m" * (preflight.REF_MAX + 1),
                           "\u00e9" * (preflight.REF_MAX // 2 + 1)):
            with self.subTest(bad=name[:40]):
                self.assertFalse(preflight.valid_branch(name))
        # The same answer as git itself for the full ref name.
        for name in good + bad:
            with self.subTest(git=name[:40]):
                ok = subprocess.run(["git", "check-ref-format", "refs/heads/" + name], env=GIT_ENV,
                                    stdin=subprocess.DEVNULL, capture_output=True).returncode == 0
                self.assertEqual(ok, preflight.valid_branch(name))

    def advert(self):
        """The real ls-remote answer preflight asks the test origin for."""
        return git(self.origin, "ls-remote", "--symref", str(self.origin), "HEAD", "refs/heads/*")

    def test_bad_advertisements_blocked(self):
        self.push_branch("alice/fix", "src/pay/a.py")
        good = self.advert()
        lines = good.splitlines()
        main_sha = git(self.origin, "rev-parse", "refs/heads/main").strip()
        fix_sha = git(self.origin, "rev-parse", "refs/heads/alice/fix").strip()
        head = f"{main_sha}\tHEAD"
        self.assertIn(head, lines)
        fix = f"{fix_sha}\trefs/heads/alice/fix"
        self.assertIn(fix, lines)
        def without(line):
            return "\n".join(l for l in lines if l != line) + "\n"
        cases = {
            "HEAD at another commit": (good.replace(head, f"{fix_sha}\tHEAD"), "the HEAD of"),
            "no HEAD commit": (without(head), "0 commits for HEAD"),
            "two HEAD commits": (good + head + "\n", "2 commits for HEAD"),
            "branch missing": (without(fix), "changed while preflight read them"),
            "extra branch": (good + f"{main_sha}\trefs/heads/new\n", "changed while preflight read them"),
            "branch moved": (good.replace(fix, f"{main_sha}\trefs/heads/alice/fix"),
                             "changed while preflight read them"),
            "branch listed twice": (good + fix + "\n", "listed twice"),
            "line without tab": (good + f"{main_sha} refs/heads/x\n", "bad ls-remote line"),
            "bad object name": (good + "zz\trefs/heads/x\n", "bad ls-remote line"),
        }
        for label, (answer, reason) in cases.items():
            with self.subTest(label), self.fake_ls_remote(answer):
                code, out, err = self.run_pf("src/pay")
                self.assertEqual(code, 2, out + err)
                self.assertIn(reason, err)
                self.assertNotIn("clear", out)
        with self.fake_ls_remote(good):
            self.assertEqual(self.run_pf("src/pay")[0], 1)

    def test_remote_changes_between_fetch_and_lookup_blocked(self):
        # The fetch sees one state; GitHub changes before the HEAD lookup. Preflight must not
        # combine the two, even when the combination would look clear.
        self.make_trunk(keep_main=True)
        git(self.seed, "checkout", "-q", "main")
        def switch_and_advance():
            self.commit_on("trunk", "docs/c.md", "trunk moves on")
            self.push_branch("topic", "src/pay/a.py", base="trunk")
            git(self.origin, "symbolic-ref", "HEAD", "refs/heads/trunk")
        def new_branch():
            self.push_branch("late", "src/pay/a.py")
        for label, change in (("default switched and advanced", switch_and_advance),
                              ("new branch", new_branch)):
            with self.subTest(label):
                real = preflight.run
                def spy(args, cwd, what, extra_env=None):
                    if "ls-remote" in args:
                        change()
                    return real(args, cwd, what, extra_env)
                git(self.origin, "symbolic-ref", "HEAD", "refs/heads/main")
                with mock.patch.object(preflight, "run", spy):
                    code, out, err = self.run_pf("src/pay")
                self.assertEqual(code, 2, out + err)
                self.assertIn("changed while preflight read them", err)
                self.assertEqual(self.run_pf("src/pay")[0], 1)

    def test_branch_name_with_line_separator_conflicts(self):
        name = "alice/x\u2028y"
        self.push_branch(name, "src/pay/a.py")
        code, out, err = self.run_pf("src/pay")
        self.assertEqual(code, 1, err)
        self.assertIn(f"branch origin/{name}: src/pay/a.py", out)

    def test_unusual_valid_default_names_accepted(self):
        for name in ("@", "/".join(["d" * 200] * 3)):
            with self.subTest(name[:20]):
                sha = git(self.origin, "rev-parse", "refs/heads/main").strip()
                git(self.origin, "update-ref", "refs/heads/" + name, sha)
                git(self.origin, "symbolic-ref", "HEAD", "refs/heads/" + name)
                git(self.origin, "update-ref", "-d", "refs/heads/main")
                self.push_branch("w" + str(len(name)), "src/pay/a.py", base="main")
                code, out, err = self.run_pf("src/pay")
                self.assertEqual(code, 1, out + err)
                self.assertIn(f"branch origin/w{len(name)}: src/pay/a.py", out)
                git(self.origin, "update-ref", "refs/heads/main", sha)
                git(self.origin, "symbolic-ref", "HEAD", "refs/heads/main")
                git(self.origin, "update-ref", "-d", "refs/heads/" + name)

    def test_good_ls_remote_answer_accepted(self):
        with self.fake_ls_remote(self.advert()):
            self.assertEqual(self.run_pf("src/pay")[0], 0)

    def test_ls_remote_failure_and_timeout_blocked(self):
        real = preflight.run
        for label, cmd, env in (("fails", ["git", "ls-remote", "--symref", "/no/such/repo.git", "HEAD"], {}),
                                ("times out", [sys.executable, "-c", "import time; time.sleep(10)"],
                                 {"PREFLIGHT_TIMEOUT": "3"})):
            def spy(args, cwd, what, extra_env=None, cmd=cmd):
                if "ls-remote" in args:
                    return real(cmd, cwd, what, extra_env)
                return real(args, cwd, what, extra_env)
            with self.subTest(label), mock.patch.object(preflight, "run", spy), \
                    mock.patch.dict(os.environ, env):
                code, out, err = self.run_pf("src/pay")
                self.assertEqual(code, 2, out + err)
                self.assertIn("cannot read the default branch (HEAD)", err)

    def test_ls_remote_uses_explicit_url_and_hardened_git(self):
        calls = []
        real = preflight.run
        def spy(args, cwd, what, extra_env=None):
            calls.append((args, extra_env))
            return real(args, cwd, what, extra_env)
        with mock.patch.object(preflight, "run", spy):
            self.assertEqual(self.run_pf("src/pay")[0], 0)
        ls = [(a, e) for a, e in calls if "ls-remote" in a]
        self.assertEqual(len(ls), 1)
        args, env = ls[0]
        self.assertEqual(args[args.index("ls-remote"):], ["ls-remote", "--symref", str(self.origin), "HEAD", "refs/heads/*"])
        self.assertEqual(env, preflight.MIRROR_ENV)
        for part in preflight.CREDENTIAL + ["--no-replace-objects", "core.commitGraph=false",
                                            f"core.hooksPath={os.devnull}"]:
            self.assertIn(part, args)

    def test_clone_and_checkout_cannot_choose_the_default(self):
        # trunk is the remote default. Everything local says alice/fix is the default; if
        # preflight believed it, alice/fix would be skipped and the run would be clear.
        self.make_trunk()
        self.push_branch("alice/fix", "src/pay/a.py", base="trunk")
        self.assertEqual(self.run_pf("docs")[0], 0)
        git(self.mirror, "symbolic-ref", "HEAD", "refs/heads/alice/fix")
        git(self.mirror, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/heads/alice/fix")
        git(self.clone, "fetch", "-q", "origin")
        git(self.clone, "remote", "set-head", "origin", "alice/fix")
        git(self.clone, "config", "init.defaultBranch", "alice/fix")
        (self.home / ".gitconfig").write_text((self.home / ".gitconfig").read_text()
                                              + "[init]\n\tdefaultBranch = alice/fix\n")
        code, out, err = self.run_pf("src/pay")
        self.assertEqual(code, 1, err)
        self.assertIn("branch origin/alice/fix: src/pay/a.py", out)
        # The mirror's HEAD is not consulted, but its config is still allowlisted.
        git(self.mirror, "config", "remote.origin.head", "refs/heads/alice/fix")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("does not allow", err)

    def prime(self):
        self.push_branch("alice/fix", "src/pay/a.py")
        code, _, err = self.run_pf("docs")
        self.assertEqual(code, 0, err)
        self.assertTrue(self.mirror.is_dir())

    def test_mirror_reused_and_refreshed(self):
        self.prime()
        self.push_branch("alice/late", "src/other/b.py")
        code, out, _ = self.run_pf("src/other")
        self.assertEqual(code, 1)
        self.assertIn("branch origin/alice/late", out)

    def test_mirror_symbolic_ref_blocked(self):
        self.prime()
        git(self.mirror, "symbolic-ref", "refs/heads/zz", "refs/heads/alice/fix")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("symbolic ref", err)

    def test_mirror_main_symref_blocked(self):
        self.prime()
        git(self.mirror, "symbolic-ref", "refs/heads/main", "refs/heads/alice/fix")
        self.assertEqual(self.run_pf("src/pay")[0], 2)

    def test_mirror_main_moved_is_corrected_by_fetch(self):
        self.prime()
        git(self.mirror, "update-ref", "refs/heads/main", "refs/heads/alice/fix")
        code, out, _ = self.run_pf("src/pay")
        self.assertEqual(code, 1)
        self.assertIn("branch origin/alice/fix: src/pay/a.py", out)

    def test_mirror_replace_object_ignored(self):
        self.prime()
        tip = git(self.mirror, "rev-parse", "refs/heads/alice/fix").strip()
        main_tree = git(self.mirror, "rev-parse", "refs/heads/main^{tree}").strip()
        fake = subprocess.run(["git", "commit-tree", main_tree, "-p", "refs/heads/main", "-m", "x"],
                              cwd=self.mirror, env=GIT_ENV, check=True, capture_output=True,
                              text=True, stdin=subprocess.DEVNULL).stdout.strip()
        git(self.mirror, "replace", tip, fake)
        code, out, _ = self.run_pf("src/pay")
        self.assertEqual(code, 1)
        self.assertIn("branch origin/alice/fix: src/pay/a.py", out)

    def test_mirror_grafts_blocked(self):
        self.prime()
        (self.mirror / "info").mkdir(exist_ok=True)
        (self.mirror / "info" / "grafts").write_text("")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("grafts", err)

    def test_mirror_alternates_blocked(self):
        self.prime()
        (self.mirror / "objects" / "info").mkdir(parents=True, exist_ok=True)
        (self.mirror / "objects" / "info" / "alternates").write_text(str(self.origin / "objects") + "\n")
        self.assertEqual(self.run_pf("src/pay")[0], 2)

    def test_mirror_redirect_config_blocked(self):
        self.prime()
        git(self.mirror, "config", f"url.{self.origin}.insteadOf", "https://github.com/o/r.git")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("does not allow", err)

    def test_mirror_origin_changed_blocked(self):
        self.prime()
        git(self.mirror, "config", "remote.origin.url", "/tmp/elsewhere.git")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("mirror origin is", err)

    def test_mirror_not_a_repo_blocked(self):
        self.mirror.mkdir(parents=True)
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("not a git repository", err)

    def test_mirror_hook_never_runs(self):
        self.prime()
        hooks = self.mirror / "hooks"
        hooks.mkdir(exist_ok=True)
        marker = pathlib.Path(self.tmp.name) / "hook-ran"
        hook = hooks / "reference-transaction"
        hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
        hook.chmod(0o755)
        self.push_branch("alice/more", "docs/c.md")
        self.run_pf("src/pay")
        self.assertFalse(marker.exists())

    def test_mirror_second_origin_url_blocked(self):
        self.prime()
        evil = pathlib.Path(self.tmp.name) / "evil.git"
        git(pathlib.Path(self.tmp.name), "clone", "-q", "--bare", "--single-branch", "-b", "main",
            str(self.origin), str(evil))
        cfg = self.mirror / "config"
        text = cfg.read_text()
        cfg.write_text(text.replace('[remote "origin"]\n', f'[remote "origin"]\n\turl = {evil}\n', 1))
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("not exactly", err)

    def test_fetch_ignores_configured_url(self):
        self.prime()
        git(self.mirror, "config", "--unset-all", "remote.origin.url")
        git(self.mirror, "config", "remote.origin.url", str(self.origin))
        self.push_branch("alice/late", "src/other/b.py")
        code, out, _ = self.run_pf("src/other")
        self.assertEqual(code, 1)
        self.assertIn("branch origin/alice/late", out)

    def test_mirror_diff_setting_blocked(self):
        self.prime()
        git(self.mirror, "config", "diff.ignoreSubmodules", "all")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("diff.ignoresubmodules", err.lower())

    def test_submodule_change_on_branch_conflicts(self):
        git(self.seed, "checkout", "-q", "-b", "sub", "main")
        sha = git(self.seed, "rev-parse", "HEAD").strip()
        git(self.seed, "update-index", "--add", "--cacheinfo", f"160000,{sha},src/pay/sub")
        git(self.seed, "commit", "-q", "-m", "sub")
        git(self.seed, "push", "-q", "origin", "sub")
        git(self.seed, "checkout", "-q", "-f", "main")
        code, out, err = self.run_pf("src/pay/sub")
        self.assertEqual(code, 1, err)
        self.assertIn("branch origin/sub: src/pay/sub", out)

    def test_mirror_not_bare_blocked(self):
        self.prime()
        git(self.mirror, "config", "core.bare", "false")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("not bare", err)

    def test_mirror_shallow_blocked(self):
        self.prime()
        sha = git(self.mirror, "rev-parse", "refs/heads/main").strip()
        (self.mirror / "shallow").write_text(sha + "\n")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("shallow", err)

    def test_user_config_redirect_ignored(self):
        self.push_branch("alice/fix", "src/pay/a.py")
        evil = pathlib.Path(self.tmp.name) / "evil.git"
        git(pathlib.Path(self.tmp.name), "clone", "-q", "--bare", "--single-branch", "-b", "main",
            str(self.origin), str(evil))
        (self.home / ".gitconfig").write_text(f'[url "{evil}"]\n\tinsteadOf = {self.origin}\n')
        code, out, err = self.run_pf("src/pay")
        self.assertEqual(code, 1, err)
        self.assertIn("branch origin/alice/fix", out)

    def test_mirror_lock_wait_names_the_mirror(self):
        import fcntl
        mirrors = self.overlay / "state" / "mirrors"
        mirrors.mkdir(parents=True, exist_ok=True)
        with open(mirrors / ".o.lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with mock.patch.object(preflight, "MIRROR_LOCK_WAIT", 0.3):
                code, _, err = self.run_pf("src/pay")
            fcntl.flock(held, fcntl.LOCK_UN)
        self.assertEqual(code, 2)
        self.assertIn("mirror lock still held", err)

    def make_graft_repo(self):
        evil = pathlib.Path(self.tmp.name) / "evil.git"
        git(pathlib.Path(self.tmp.name), "clone", "-q", "--bare", str(self.mirror), str(evil))
        main = git(evil, "rev-parse", "refs/heads/main").strip()
        tip = git(evil, "rev-parse", "refs/heads/alice/fix").strip()
        parents = git(evil, "rev-parse", f"{main}^@").split()
        (evil / "info").mkdir(exist_ok=True)
        (evil / "info" / "grafts").write_text(" ".join([main, *parents, tip]) + "\n")
        return evil

    def test_mirror_commit_graph_cache_removed_and_ignored(self):
        self.prime()
        git(self.mirror, "commit-graph", "write", "--reachable")
        info = self.mirror / "objects" / "info"
        self.assertTrue((info / "commit-graph").exists() or (info / "commit-graphs").exists())
        code, out, _ = self.run_pf("src/pay")
        self.assertEqual(code, 1)
        self.assertIn("branch origin/alice/fix", out)
        self.assertFalse((info / "commit-graph").exists() or (info / "commit-graphs").exists())

    def test_commit_graph_turned_off_for_every_git_call(self):
        calls = []
        real = preflight.run
        def spy(args, *rest, **kw):
            calls.append(args)
            return real(args, *rest, **kw)
        with mock.patch.object(preflight, "run", spy):
            self.assertEqual(self.run_pf("src/pay")[0], 0)
        git_calls = [a for a in calls if a[0] == "git" and "clone" not in a]
        self.assertTrue(git_calls)
        for a in git_calls:
            self.assertIn("core.commitGraph=false", a)

    def test_preflight_writes_no_commit_graph(self):
        self.prime()
        for n in range(3):
            self.push_branch(f"more{n}", "docs/c.md")
            self.assertIn(self.run_pf("docs")[0], (0, 1))
        self.assertFalse((self.mirror / "objects" / "info" / "commit-graph").exists())
        self.assertFalse((self.mirror / "objects" / "info" / "commit-graphs").exists())

    def test_mirror_that_git_does_not_see_as_a_repo_blocked(self):
        self.prime()
        evil = self.make_graft_repo()
        parent = self.mirror.parent
        for name in ("HEAD", "config", "objects", "refs", "info"):
            src = evil / name
            if src.is_dir():
                shutil.copytree(src, parent / name)
            elif src.exists():
                shutil.copy(src, parent / name)
        shutil.rmtree(self.mirror / "refs")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("--git-dir", err)

    def test_mirror_gitdir_file_blocked(self):
        self.prime()
        evil = self.make_graft_repo()
        (self.mirror / ".git").write_text(f"gitdir: {evil}\n")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn(".git", err)

    def test_mirror_commondir_blocked(self):
        self.prime()
        evil = self.make_graft_repo()
        (self.mirror / "commondir").write_text(f"{evil}\n")
        code, _, err = self.run_pf("src/pay")
        self.assertEqual(code, 2)
        self.assertIn("commondir", err)

    def test_mirror_config_key_case_and_spaces_blocked(self):
        self.prime()
        cfg = self.mirror / "config"
        base = cfg.read_text()
        for extra in ('[remote "ORIGIN"]\n\turl = /tmp/x\n',
                      '[remote "origin.url core.bare remote.origin"]\n\turl = /tmp/x\n'):
            with self.subTest(extra=extra):
                cfg.write_text(base + extra)
                code, _, err = self.run_pf("src/pay")
                self.assertEqual(code, 2)
                self.assertIn("does not allow", err)
        cfg.write_text(base)

    def test_branch_named_head_on_origin_conflicts(self):
        self.push_branch("alice/fix", "src/pay/a.py")
        sha = git(self.origin, "rev-parse", "refs/heads/alice/fix").strip()
        git(self.origin, "update-ref", "refs/heads/HEAD", sha)
        git(self.origin, "update-ref", "-d", "refs/heads/alice/fix")
        code, out, err = self.run_pf("src/pay")
        self.assertEqual(code, 1, err)
        self.assertIn("branch origin/HEAD: src/pay/a.py", out)

    def test_repo_flag_without_checkout(self):
        self.push_branch("alice/fix", "src/pay/a.py")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            code = preflight.main(["--repo", "O/R", "--path", "src/pay"], out=out)
        self.assertEqual(code, 1, err.getvalue())

    def test_repo_and_repo_dir_together_blocked(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            code = preflight.main(["--repo", "o/r", "--repo-dir", str(self.clone), "--path", "x"], out=out)
        self.assertEqual(code, 2)

    def test_lookalike_host_blocked(self):
        git(self.clone, "remote", "set-url", "origin", "https://notgithub.com/o/r.git")
        self.assertEqual(self.run_pf("src/pay")[0], 2)

    def test_closed_stdout_keeps_exit_code(self):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run(["sh", "-c", f'"{sys.executable}" "{HERE / "preflight.py"}" --repo o/r --path ../x >&-'],
                           env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(r.returncode, 2)
        self.assertIn("bad input", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        r = subprocess.run(["sh", "-c", f'"{sys.executable}" "{HERE / "preflight.py"}" --help | true'],
                           env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertNotIn("Exception ignored", r.stderr)

    def test_git_env_from_hooks_ignored(self):
        other = pathlib.Path(self.tmp.name) / "other"
        git(pathlib.Path(self.tmp.name), "init", "-q", str(other))
        with mock.patch.dict(os.environ, {"GIT_DIR": str(other / ".git")}):
            code, out, err = self.run_pf("src/pay")
        self.assertEqual(code, 0, err)
        self.assertIn("o/r", out)


if __name__ == "__main__":
    unittest.main()
