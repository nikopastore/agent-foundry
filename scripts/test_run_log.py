"""Tests for scripts/run_log.py."""
import io
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_log as rlog  # noqa: E402


class RunLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.overlay = pathlib.Path(self.tmp.name) / "overlay"
        self.overlay.mkdir()
        env = mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": str(self.overlay)})
        env.start()
        self.addCleanup(env.stop)

    def test_add_sanitizes_tabs_and_prints_summary(self):
        out = io.StringIO()
        code = rlog.main(["add", "--ticket", "T-7", "--step", "build",
                          "--decision", "added\tfoo\nbar", "--command", "pnpm test",
                          "--result", "PASS"], out)
        self.assertEqual(code, 0, out.getvalue())
        code = rlog.main(["add", "--ticket", "T-7", "--step", "e2e",
                          "--decision", "login ok", "--result", "PASS"], out)
        self.assertEqual(code, 0)
        tsv = (self.overlay / "state" / "runs" / "T-7.tsv").read_text()
        self.assertEqual(len(tsv.splitlines()), 3)
        self.assertIn("added foo bar", tsv)
        s_out = io.StringIO()
        self.assertEqual(rlog.main(["summary", "--ticket", "T-7", "--last", "1"], s_out), 0)
        self.assertIn("2 steps (PASS=2)", s_out.getvalue())
        self.assertIn("e2e [PASS]: login ok", s_out.getvalue())

    def test_refuses_bad_ticket_and_blocks_missing_log(self):
        with mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(rlog.main(["add", "--ticket", "../bad", "--step", "x",
                                        "--decision", "d", "--result", "PASS"]), 1)
            self.assertEqual(rlog.main(["summary", "--ticket", "T-99"]), 2)


if __name__ == "__main__":
    unittest.main()
