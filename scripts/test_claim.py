"""Tests for scripts/claim.py. Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts/test_claim.py"""
import datetime
import io
import json
import os
import pathlib
import select
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import claim  # noqa: E402


def closed_reader(args, env, read=0, timeout=60):
    """Run args with stdout to a pipe that is closed after `read` bytes. Return (exit code, stderr).

    Every wait is bounded by timeout. On a timeout the child is killed, its pipes are closed,
    and subprocess.TimeoutExpired is raised.
    """
    proc = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.monotonic() + timeout
    try:
        got = 0
        while got < read:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
                raise subprocess.TimeoutExpired(args, timeout)
            chunk = os.read(proc.stdout.fileno(), read - got)
            if not chunk:
                break
            got += len(chunk)
        proc.stdout.close()
        _, err = proc.communicate(timeout=max(0.0, deadline - time.monotonic()))
        return proc.returncode, err.decode()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        proc.stdout.close()
        proc.stderr.close()

T0 = datetime.datetime(2026, 11, 23, 12, 0, 0, tzinfo=datetime.timezone.utc)
A = "acct-a@tower:s1"
B = "acct-b@mac:s2"


class ClaimTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.overlay = pathlib.Path(self.tmp.name)
        self.folder = self.overlay / "state" / "claims"
        self.folder.mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": str(self.overlay)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.tmp.cleanup)
        self.clock = T0
        clock = mock.patch.object(claim, "now", lambda: self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def run_claim(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            code = claim.main(list(args), out=out)
        return code, out.getvalue(), err.getvalue()

    def take(self, ticket, holder, *paths, repo="o/r", hours="8"):
        args = ["take", "--repo", repo, "--ticket", ticket, "--holder", holder, "--hours", hours]
        for p in paths:
            args += ["--path", p]
        return self.run_claim(*args)

    def test_take_then_check_other_holder_conflicts(self):
        self.assertEqual(self.take("T1", A, "src/pay")[0], 0)
        code, out, _ = self.run_claim("check", "--repo", "o/r", "--path", "src/pay/x.py", "--holder", B)
        self.assertEqual(code, 1)
        self.assertIn("T1 held by " + A, out)

    def test_own_claims_are_not_conflicts(self):
        self.take("T1", A, "src/pay")
        code, _, _ = self.run_claim("check", "--repo", "o/r", "--path", "src/pay", "--holder", A)
        self.assertEqual(code, 0)

    def test_overlap_refused_both_directions(self):
        self.take("T1", A, "src/pay")
        self.assertEqual(self.take("T2", B, "src/pay/a.py")[0], 1)
        self.assertEqual(self.take("T3", B, "src")[0], 1)
        self.assertEqual(self.take("T4", B, ".")[0], 1)

    def test_whole_repo_claim_blocks_everything(self):
        self.take("T1", A, ".")
        self.assertEqual(self.take("T2", B, "docs/x.md")[0], 1)

    def test_siblings_and_prefix_names_do_not_overlap(self):
        self.take("T1", A, "src/pay")
        self.assertEqual(self.take("T2", B, "src/payments")[0], 0)
        self.assertEqual(self.take("T3", B, "src/other")[0], 0)

    def test_other_repo_does_not_overlap(self):
        self.take("T1", A, "src")
        self.assertEqual(self.take("T1", B, "src", repo="o/other")[0], 0)

    def test_same_ticket_other_holder_refused(self):
        self.take("T1", A, "a")
        code, _, err = self.take("T1", B, "b")
        self.assertEqual(code, 1)
        self.assertIn("already claimed", err)

    def test_expired_claim_does_not_block_and_can_be_taken_over(self):
        self.take("T1", A, "src", hours="1")
        self.clock = T0 + datetime.timedelta(hours=2)
        self.assertEqual(self.run_claim("check", "--repo", "o/r", "--path", "src", "--holder", B)[0], 0)
        code, out, _ = self.take("T1", B, "src")
        self.assertEqual(code, 0)
        self.assertIn("took over expired claim", out)

    def test_expiry_boundary_is_expired(self):
        self.take("T1", A, "src", hours="1")
        self.clock = T0 + datetime.timedelta(hours=1)
        self.assertEqual(self.take("T2", B, "src")[0], 0)

    def test_release_by_other_holder_refused(self):
        self.take("T1", A, "src")
        code, _, err = self.run_claim("release", "--repo", "o/r", "--ticket", "T1", "--holder", B)
        self.assertEqual(code, 1)
        self.assertIn("not yours", err)
        self.assertTrue(any(self.folder.glob("*.json")))

    def test_release_by_holder_frees_paths(self):
        self.take("T1", A, "src")
        self.assertEqual(self.run_claim("release", "--repo", "o/r", "--ticket", "T1", "--holder", A)[0], 0)
        self.assertEqual(self.take("T2", B, "src")[0], 0)

    def test_renew_extends(self):
        self.take("T1", A, "src", hours="1")
        self.clock = T0 + datetime.timedelta(minutes=50)
        self.assertEqual(self.run_claim("renew", "--repo", "o/r", "--ticket", "T1", "--holder", A, "--hours", "2")[0], 0)
        self.clock = T0 + datetime.timedelta(hours=2)
        self.assertEqual(self.take("T2", B, "src")[0], 1)

    def test_renew_after_expiry_refused_when_paths_taken(self):
        self.take("T1", A, "src", hours="1")
        self.clock = T0 + datetime.timedelta(hours=2)
        self.take("T2", B, "src/x")
        code, _, err = self.run_claim("renew", "--repo", "o/r", "--ticket", "T1", "--holder", A)
        self.assertEqual(code, 1)
        self.assertIn("now held", err)

    def test_renew_by_other_holder_refused(self):
        self.take("T1", A, "src")
        self.assertEqual(self.run_claim("renew", "--repo", "o/r", "--ticket", "T1", "--holder", B)[0], 1)

    def test_bad_paths_refused(self):
        for bad in ("/etc/passwd", "../x", "a/../../b", "src/*.py", "src/a?.py", "a\\b", " "):
            with self.subTest(bad=bad):
                self.assertEqual(self.take("T1", A, bad)[0], 1)
        self.assertEqual(list(self.folder.glob("*.json")), [])

    def test_bad_ids_refused(self):
        self.assertEqual(self.take("../T1", A, "src")[0], 1)
        self.assertEqual(self.take("T1", "a b", "src")[0], 1)
        self.assertEqual(self.take("T1", A, "src", repo="no-slash")[0], 1)
        self.assertEqual(self.take("T1", A, "src", repo=".x/y")[0], 1)

    def test_hours_limits(self):
        self.assertEqual(self.take("T1", A, "src", hours="0")[0], 1)
        self.assertEqual(self.take("T1", A, "src", hours="0.001")[0], 1)
        self.assertEqual(self.take("T1", A, "src", hours="73")[0], 1)
        self.assertEqual(self.take("T1", A, "src", hours="nan")[0], 1)

    def test_path_normalised(self):
        self.take("T1", A, "./src//pay/")
        data = json.loads(next(self.folder.glob("*.json")).read_text())
        self.assertEqual(data["paths"], ["src/pay"])

    def test_overlay_unset_blocked(self):
        with mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": ""}):
            self.assertEqual(self.take("T1", A, "src")[0], 2)

    def test_missing_folder_blocked(self):
        with mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": str(self.overlay / "nope")}):
            self.assertEqual(self.run_claim("check", "--repo", "o/r", "--path", "x")[0], 2)

    def test_corrupt_claim_blocks_check(self):
        claim.claim_file(self.folder, "o/r", "T9").write_text("{not json")
        code, _, err = self.run_claim("check", "--repo", "o/r", "--path", "x")
        self.assertEqual(code, 2)
        self.assertIn("BLOCKED", err)

    def test_claim_missing_field_blocks(self):
        claim.claim_file(self.folder, "o/r", "T9").write_text(json.dumps({"repo": "o/r"}))
        self.assertEqual(self.run_claim("check", "--repo", "o/r", "--path", "x")[0], 2)

    def test_empty_paths_list_blocks(self):
        self.take("T1", A, "src")
        f = next(self.folder.glob("*.json"))
        data = json.loads(f.read_text())
        data["paths"] = []
        f.write_text(json.dumps(data))
        self.assertEqual(self.run_claim("check", "--repo", "o/r", "--path", "x")[0], 2)

    def test_paths_as_string_blocks(self):
        self.take("T1", A, "src")
        f = next(self.folder.glob("*.json"))
        data = json.loads(f.read_text())
        data["paths"] = "src"
        f.write_text(json.dumps(data))
        code, _, err = self.run_claim("check", "--repo", "o/r", "--path", "src/pay", "--holder", B)
        self.assertEqual(code, 2)
        self.assertIn("paths is not a non-empty list", err)

    def test_unexpected_entry_blocks(self):
        for name in ("notes.txt", ".hidden.json", "o__r__T1.json", "x.tmp"):
            with self.subTest(name=name):
                (self.folder / name).write_text("{}")
                self.assertEqual(self.run_claim("check", "--repo", "o/r", "--path", "x")[0], 2)
                (self.folder / name).unlink()

    def test_hand_edited_path_not_in_normal_form_blocks(self):
        self.take("T1", A, "src")
        f = next(self.folder.glob("*.json"))
        data = json.loads(f.read_text())
        data["paths"] = ["src/"]
        f.write_text(json.dumps(data))
        self.assertEqual(self.run_claim("check", "--repo", "o/r", "--path", "src/x", "--holder", B)[0], 2)

    def test_renamed_claim_file_blocks(self):
        self.take("T1", A, "src")
        f = next(self.folder.glob("*.json"))
        f.rename(claim.claim_file(self.folder, "o/r", "OTHER"))
        self.assertEqual(self.run_claim("check", "--repo", "o/r", "--path", "x")[0], 2)

    def test_names_that_joined_badly_do_not_collide(self):
        self.assertEqual(self.take("c__d", A, "src", repo="a/b")[0], 0)
        self.assertEqual(self.take("d", A, "docs", repo="a/b__c")[0], 0)
        self.assertEqual(len(list(self.folder.glob("*.json"))), 2)
        self.assertEqual(self.take("T9", B, "src", repo="a/b")[0], 1)

    def test_repo_case_does_not_matter(self):
        self.assertEqual(self.take("T1", A, "src", repo="O/R")[0], 0)
        self.assertEqual(self.take("T1", B, "src", repo="o/r")[0], 1)
        self.assertEqual(self.take("T2", B, "src/x", repo="o/R")[0], 1)
        code, _, _ = self.run_claim("check", "--repo", "o/r", "--path", "src", "--holder", B)
        self.assertEqual(code, 1)

    def test_bracket_paths_are_literal(self):
        self.assertEqual(self.take("T1", A, "app/[id]")[0], 0)
        self.assertEqual(self.take("T2", B, "app/[id]/page.tsx")[0], 1)
        self.assertEqual(self.take("T3", B, "app/(tabs)")[0], 0)

    def test_lock_wait_times_out_blocked(self):
        import fcntl
        with open(self.folder / ".lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            # flock locks belong to the open file, so a second open in this process waits too.
            with mock.patch.object(claim, "LOCK_WAIT", 0.3):
                code, _, err = self.take("T1", A, "src")
            fcntl.flock(held, fcntl.LOCK_UN)
        self.assertEqual(code, 2)
        self.assertIn("lock still held", err)

    def test_unexpected_error_is_blocked_without_traceback(self):
        with mock.patch.object(claim, "load_all", side_effect=RuntimeError("boom")):
            code, _, err = self.run_claim("check", "--repo", "o/r", "--path", "x")
        self.assertEqual(code, 2)
        self.assertIn("BLOCKED: unexpected RuntimeError: boom", err)
        self.assertNotIn("Traceback", err)

    def test_list_hides_expired_unless_all(self):
        self.take("T1", A, "src", hours="1")
        self.take("T2", A, "docs", hours="8")
        self.clock = T0 + datetime.timedelta(hours=2)
        rows = json.loads(self.run_claim("list")[1])
        self.assertEqual([r["ticket"] for r in rows], ["T2"])
        rows = json.loads(self.run_claim("list", "--all")[1])
        self.assertEqual(sorted(r["ticket"] for r in rows), ["T1", "T2"])

    def test_no_temp_files_left(self):
        self.take("T1", A, "src")
        self.assertEqual(sorted(p.suffix for p in self.folder.iterdir() if p.name != ".lock"), [".json"])


class OutputTest(unittest.TestCase):
    """A closed or broken stdout never changes the exit code and never prints a traceback."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        (pathlib.Path(self.tmp.name) / "state" / "claims").mkdir(parents=True)
        self.env = dict(os.environ, FOUNDRY_OVERLAY=self.tmp.name, PYTHONDONTWRITEBYTECODE="1")

    def sh(self, line):
        return subprocess.run(["sh", "-c", line], env=self.env, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=60)

    def test_take_with_stdout_closed_exits_0(self):
        r = self.sh(f'"{sys.executable}" "{HERE / "claim.py"}" take --repo o/r --ticket T1 '
                    f'--holder a --path p >&-')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(len(list((pathlib.Path(self.tmp.name) / "state" / "claims").glob("*.json"))), 1)

    def test_refused_with_stdout_closed_exits_1(self):
        self.sh(f'"{sys.executable}" "{HERE / "claim.py"}" take --repo o/r --ticket T1 --holder a --path p')
        r = self.sh(f'"{sys.executable}" "{HERE / "claim.py"}" take --repo o/r --ticket T2 '
                    f'--holder b --path p >&-')
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def run_to_closed_reader(self, *args, read=0):
        """Run claim.py with stdout to a pipe that is closed after `read` bytes."""
        return closed_reader([sys.executable, str(HERE / "claim.py"), *args], self.env, read=read)

    def fill(self, n):
        folder = pathlib.Path(self.tmp.name) / "state" / "claims"
        for i in range(n):
            claim.write_claim(claim.claim_file(folder, "o/r", f"T{i}"),
                              {"repo": "o/r", "ticket": f"T{i}", "paths": [f"p{i}"], "holder": f"h{i}",
                               "branch": "", "taken_at": "2099-01-01T00:00:00Z",
                               "expires_at": "2099-01-01T08:00:00Z"})

    def test_list_to_closed_reader_is_blocked(self):
        # 3000 claims is about 700 KB: more than any pipe buffer, so the reader closes mid-write.
        for n, read in ((2, 0), (3000, 20)):
            with self.subTest(claims=n, read=read):
                self.fill(n)
                code, err = self.run_to_closed_reader("list", read=read)
                self.assertEqual(code, 2, err)
                self.assertIn("BLOCKED", err)
                self.assertNotIn("Traceback", err)
                self.assertNotIn("Exception ignored", err)

    @unittest.skipUnless(os.path.exists("/dev/full"), "needs /dev/full")
    def test_list_and_check_to_full_disk_are_blocked(self):
        self.fill(2)
        for cmd in ("list", "check --repo o/r --path qq"):
            with self.subTest(cmd=cmd):
                r = self.sh(f'"{sys.executable}" "{HERE / "claim.py"}" {cmd} >/dev/full')
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("BLOCKED", r.stderr)

    def test_unbuffered_actions_done_exit_0(self):
        env = dict(self.env, PYTHONUNBUFFERED="1")
        base = f'"{sys.executable}" "{HERE / "claim.py"}"'
        folder = pathlib.Path(self.tmp.name) / "state" / "claims"
        for cmd, files in (("take --repo o/r --ticket T1 --holder a --path p", 1),
                           ("renew --repo o/r --ticket T1 --holder a", 1),
                           ("release --repo o/r --ticket T1 --holder a", 0)):
            for sink in (">&-", "| true") + ((">/dev/full",) if os.path.exists("/dev/full") else ()):
                with self.subTest(cmd=cmd, sink=sink):
                    if cmd.startswith("renew") or cmd.startswith("release"):
                        subprocess.run(["sh", "-c", f"{base} take --repo o/r --ticket T1 --holder a --path p >/dev/null"],
                                       env=self.env, stdin=subprocess.DEVNULL, check=False)
                    r = subprocess.run(["bash", "-c", f"set -o pipefail; {base} {cmd} {sink}"], env=env,
                                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertNotIn("BLOCKED", r.stderr)
                    self.assertEqual(len(list(folder.glob("*.json"))), files)
                    if files == 0:
                        continue
                    subprocess.run(["sh", "-c", f"{base} release --repo o/r --ticket T1 --holder a >/dev/null"],
                                   env=self.env, stdin=subprocess.DEVNULL, check=False)

    def test_list_with_stdout_closed_is_blocked(self):
        self.fill(2)
        r = self.sh(f'"{sys.executable}" "{HERE / "claim.py"}" list >&-')
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("stdout is closed", r.stderr)

    @unittest.skipUnless(os.path.exists("/dev/full"), "needs /dev/full")
    def test_check_conflict_to_full_disk_is_blocked(self):
        self.sh(f'"{sys.executable}" "{HERE / "claim.py"}" take --repo o/r --ticket T1 --holder a --path p >/dev/null')
        r = self.sh(f'"{sys.executable}" "{HERE / "claim.py"}" check --repo o/r --path p --holder z >/dev/full')
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_check_to_closed_reader_is_blocked_not_clear(self):
        code, err = self.run_to_closed_reader("check", "--repo", "o/r", "--path", "qq")
        self.assertEqual(code, 2, err)
        self.assertNotIn("Traceback", err)

    def test_take_to_closed_reader_is_done(self):
        code, err = self.run_to_closed_reader("take", "--repo", "o/r", "--ticket", "T1", "--holder", "a",
                                              "--path", "p")
        self.assertEqual(code, 0, err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(list((pathlib.Path(self.tmp.name) / "state" / "claims").glob("*.json"))), 1)

    def test_help_to_closed_reader_is_clean(self):
        r = self.sh(f'"{sys.executable}" "{HERE / "claim.py"}" --help | true')
        self.assertNotIn("Exception ignored", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


class ClosedReaderTest(unittest.TestCase):
    def test_child_that_closes_stderr_and_keeps_running_is_killed_in_time(self):
        child = [sys.executable, "-c", "import os, time\nos.close(2)\ntime.sleep(30)\n"]
        start = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            closed_reader(child, dict(os.environ), timeout=0.5)
        self.assertLess(time.monotonic() - start, 10)

    def test_silent_child_times_out_on_the_first_read(self):
        child = [sys.executable, "-c", "import time\ntime.sleep(30)\n"]
        start = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            closed_reader(child, dict(os.environ), read=1, timeout=0.5)
        self.assertLess(time.monotonic() - start, 10)


class RaceTest(unittest.TestCase):
    """Many processes take the same paths at once. Exactly one may win."""

    def test_only_one_writer_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp) / "state" / "claims"
            folder.mkdir(parents=True)
            env = dict(os.environ, FOUNDRY_OVERLAY=tmp, PYTHONDONTWRITEBYTECODE="1")
            procs = [subprocess.Popen(
                [sys.executable, str(HERE / "claim.py"), "take", "--repo", "o/r", "--ticket", f"T{i}",
                 "--holder", f"h{i}", "--path", "src"],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for i in range(12)]
            codes = [p.wait(timeout=60) for p in procs]
            self.assertEqual(codes.count(0), 1, codes)
            self.assertEqual(codes.count(1), 11, codes)
            self.assertEqual(len(list(folder.glob("*.json"))), 1)

    def test_take_waits_for_the_lock(self):
        import fcntl
        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp) / "state" / "claims"
            folder.mkdir(parents=True)
            env = dict(os.environ, FOUNDRY_OVERLAY=tmp, PYTHONDONTWRITEBYTECODE="1")
            with open(folder / ".lock", "a") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                proc = subprocess.Popen(
                    [sys.executable, str(HERE / "claim.py"), "take", "--repo", "o/r", "--ticket", "T1",
                     "--holder", "h1", "--path", "src"],
                    env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        proc.wait(timeout=2)
                    self.assertEqual(list(folder.glob("*.json")), [])
                finally:
                    fcntl.flock(held, fcntl.LOCK_UN)
            self.assertEqual(proc.wait(timeout=60), 0)
            self.assertEqual(len(list(folder.glob("*.json"))), 1)


if __name__ == "__main__":
    unittest.main()
