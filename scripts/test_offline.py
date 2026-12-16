import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claim
import offline


class Offline(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.home, self.remote = root / "work", root / "central"
        for sub in ("state/claims", "reviews"):
            (self.remote / sub).mkdir(parents=True)
        self.log = self.remote / "reviews/reviews.jsonl"
        self.log.touch()
        (self.remote / "protected-paths.json").write_text('{"protected":["guard"],"tier3":["critical"]}')
        env = patch.dict(os.environ, FOUNDRY_OVERLAY=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        self.scope = ["--repo", "org/product", "--ticket", "T1", "--holder", "a@mac:1"]
        self.take = ["take", *self.scope, "--path", "app/view", "--branch", "feat/a"]
        self.init = ["init", "--source", str(self.remote), "--decision", "D1",
                     "--scope", "org/product#T1", "--hours", "1"]
        self.record = ["queue", *self.scope, "--event", "verified", "--sha", "a"*40]
        self.sync = ["sync", "--target", str(self.remote)]

    def run_cli(self, args, expected=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = offline.main(args)
        self.assertEqual(code, expected, out.getvalue())
        return json.loads(out.getvalue())

    def prepare(self):
        self.run_cli(self.init)
        self.assertEqual(claim.main(self.take, io.StringIO()), 0)
        self.run_cli(self.record)

    def test_init(self):
        self.run_cli(self.init[:-1]+["0"], 1)
        self.prepare()
        self.run_cli(self.init, 1)
        self.assertFalse(list((self.remote/"state/claims").glob("*.json")))
        row = claim.load_all(self.home/"state/claims")[0]
        self.assertLessEqual((row["_expires"]-claim.now()).total_seconds(), 3600)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(claim.main(["take", "--repo", "org/product", "--ticket", "T2",
                                         "--holder", "other@mac:2", "--path", "other"], io.StringIO()), 1)
        self.assertIn("outside outage scope", err.getvalue())
        later = claim.now() + claim.datetime.timedelta(hours=2)
        with patch.object(claim, "now", return_value=later):
            self.assertEqual(claim.main(self.take, io.StringIO()), 1)
            self.assertEqual(claim.main(["renew", *self.scope], io.StringIO()), 1)
            self.run_cli(self.record, 1)
            self.assertEqual(claim.main(["release", *self.scope], io.StringIO()), 0)
            self.run_cli(self.sync)

    def test_no_inherited_approval(self):
        old = dict(repo="org/product", sha="a"*40, branch="feat/a", outcome="approve", at=claim.stamp(claim.now()))
        self.log.write_text(json.dumps(old))
        self.prepare()
        self.assertEqual((self.home/"reviews/reviews.jsonl").read_bytes(), b"")
        self.run_cli(self.sync)
        self.log.write_text(json.dumps(dict(old, outcome="changes")))
        self.assertEqual(self.run_cli(self.sync, 1)["pending"], 1)
        (self.remote/"protected-paths.json").write_text('{"protected":[],"tier3":[]}')
        self.assertIn("policy", str(self.run_cli(self.sync, 1)))

    def test_queue(self):
        self.prepare()
        self.run_cli(self.record)
        self.run_cli(self.record+["--ticket", "OTHER"], 1)
        self.run_cli(self.record+["--ref", "../outside"], 1)
        self.run_cli(self.record+["--event","decision","--ref","D2"])
        self.assertEqual(self.run_cli(["status"])["pending"], 2)
        self.assertEqual(self.log.read_bytes(), b"")

        records = list((self.home/"pending").glob("*.json"))
        self.assertEqual(sorted(json.loads(p.read_text())["sequence"] for p in records), [1, 2])
        forged = dict(json.loads(records[0].read_text()), ticket="OTHER")
        offline.store(self.home/"pending"/(offline.digest(forged)+".json"), forged)
        self.run_cli(self.sync, 1)

    def test_snapshot(self):
        with patch.dict(os.environ, FOUNDRY_OVERLAY=str(self.remote)):
            self.assertEqual(claim.main(self.take, io.StringIO()), 0)
        self.run_cli(self.init, 1)
        self.run_cli(self.init[:5]+["--scope","org/product#T2","--hours","1"])
        self.assertEqual(len(claim.load_all(self.home/"state/claims")), 1)
        with patch.dict(os.environ, FOUNDRY_OVERLAY=str(self.home.parent/"third")):
            self.run_cli(self.init+["--source",str(self.home)], 1)
        with patch.dict(os.environ, FOUNDRY_OVERLAY=str(self.remote/"nested")):
            self.run_cli(self.init, 1)

    def test_sync(self):
        self.prepare()
        self.assertEqual(claim.main(["release", *self.scope], io.StringIO()), 0)
        def lost(cmd, input, **kw):
            self.assertEqual(cmd[-1], "~/.local/bin/foundry offline receive")
            offline.receive(self.remote, json.loads(input))
            raise subprocess.TimeoutExpired(cmd, 5)
        with patch.object(subprocess, "run", side_effect=lost):
            self.run_cli(["sync", "--host", "central"], 2)
        self.assertEqual(self.run_cli(["status"])["pending"], 1)
        def success(cmd, input, **kw):
            with patch.dict(os.environ, FOUNDRY_OVERLAY=str(self.remote)), patch("sys.stdin", io.StringIO(input)):
                reply = self.run_cli(["receive"])
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(reply))
        with patch.object(subprocess, "run", side_effect=success):
            self.assertEqual(self.run_cli(["sync","--host","central"])["staged"], 1)
        self.run_cli(self.sync)
        self.assertEqual(self.run_cli(["status"])["pending"], 0)
        inbox = self.remote/"state/offline-inbox"
        self.assertEqual(len(list(inbox.glob("*.json"))), 1)
        self.assertEqual(self.log.read_bytes(), b"")
        self.run_cli(["sync", "--host=-oProxy"], 1)

    def test_conflict(self):
        self.prepare()
        with patch.dict(os.environ, FOUNDRY_OVERLAY=str(self.remote)):
            other = ["take","--repo","org/product","--ticket","B","--path","app",
                     "--holder","b@central:1","--branch","feat/b"]
            self.assertEqual(claim.main(other, io.StringIO()), 0)
        result = self.run_cli(self.sync, 1)
        self.assertIn("claim",str(result))
        self.assertFalse(list((self.remote/"state/offline-inbox").glob("*.json")))
        with patch.dict(os.environ, FOUNDRY_OVERLAY=str(self.remote)):
            self.assertEqual(claim.main(["release","--repo","org/product","--ticket","B",
                                         "--holder","b@central:1"], io.StringIO()), 0)
        row = dict(repo="org/product",sha="a"*40,branch="feat/a",outcome="changes",at=claim.stamp(claim.now()))
        self.log.write_text(json.dumps(row))
        self.assertIn("review",str(self.run_cli(self.sync, 1)))
        self.assertEqual(json.loads(self.log.read_text()), row)
        self.log.write_text("broken")
        self.run_cli(self.sync, 2)
        self.assertEqual(self.run_cli(["status"])["pending"], 1)
        self.log.write_text(json.dumps(dict(row,branch="feat/b",sha="b"*40)))
        self.run_cli(self.sync)
