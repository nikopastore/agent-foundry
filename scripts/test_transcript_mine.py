"""Tests for scripts/transcript_mine.py."""
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import transcript_mine as tm  # noqa: E402


class TranscriptMineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def test_interventions_extracts_redirects_and_redacts_secrets(self):
        fake_key = "sk-ant-" + "A" * 24
        rows = [
            {"role": "assistant", "content": "No, wait I will not do that"},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "content": "No, tool output"},
            ]}},
            {"type": "user", "timestamp": "2026-12-01T10:00:00Z", "message": {"role": "user", "content": [
                {"type": "text", "text": f"No, stop editing src/auth.ts and use {fake_key} instead"},
            ]}},
            {"role": "user", "content": "Please run the test suite now"},
        ]
        (self.root / "session.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        (self.root / "notes.md").write_text("Normal heading\n\nActually, revert that migration.\n", encoding="utf-8")

        out = io.StringIO()
        code = tm.main(["interventions", "--dir", str(self.root), "--json"], out)
        self.assertEqual(code, 0, out.getvalue())
        data = json.loads(out.getvalue())
        self.assertEqual(data["total"], 2)
        joined = json.dumps(data)
        self.assertNotIn(fake_key, joined)
        self.assertIn("[REDACTED:anthropic-key]", joined)
        self.assertIn("no", data["cue_counts"])
        self.assertIn("actually", data["cue_counts"])

    def test_interventions_excludes_subagent_tool_results_and_boilerplate(self):
        (self.root / "subagents").mkdir()
        (self.root / "subagents" / "run.jsonl").write_text(
            json.dumps({"role": "user", "content": "No, stop inside subagent"}) + "\n", encoding="utf-8"
        )
        (self.root / "tool-results").mkdir()
        (self.root / "tool-results" / "out.txt").write_text("No, tool result text\n", encoding="utf-8")
        (self.root / "agent-123.jsonl").write_text(
            json.dumps({"role": "user", "content": "Do not do that in agent log"}) + "\n", encoding="utf-8"
        )
        (self.root / "hook-pre.txt").write_text("Stop hook text\n", encoding="utf-8")
        (self.root / "output.txt").write_text("Stop command output\n", encoding="utf-8")
        (self.root / "main.jsonl").write_text("\n".join([
            json.dumps({"role": "user", "content": "<system-reminder>Never do X</system-reminder>"}),
            json.dumps({"role": "user", "content": "Stop editing Makefiles on this branch"}),
        ]) + "\n", encoding="utf-8")

        out = io.StringIO()
        code = tm.main(["interventions", "--dir", str(self.root), "--json"], out)
        self.assertEqual(code, 0, out.getvalue())
        data = json.loads(out.getvalue())
        self.assertEqual(data["total"], 1)
        self.assertIn("Makefiles", data["items"][0]["excerpt"])

    def test_interventions_skips_memory_files_and_automated_prompts(self):
        (self.root / "memory").mkdir()
        (self.root / "memory" / "feedback-example.md").write_text(
            "Never push without asking.\n\nActually, do not merge on red.\n", encoding="utf-8"
        )
        (self.root / "main.jsonl").write_text("\n".join([
            json.dumps({"role": "user", "content": "Coordinator check-in: do not answer prompts"}),
            json.dumps({"role": "user", "content": "New ticket for you: stop the old worker first"}),
            json.dumps({"role": "user", "content": "Answer: no, keep the branch"}),
            json.dumps({"role": "user", "content": "go Addendum 3: do not rebase"}),
            json.dumps({"role": "user", "content": "A process crashed on this machine, do not restart it"}),
            json.dumps({"role": "user", "content": "No, revert the lockfile change"}),
        ]) + "\n", encoding="utf-8")

        out = io.StringIO()
        code = tm.main(["interventions", "--dir", str(self.root), "--json"], out)
        self.assertEqual(code, 0, out.getvalue())
        data = json.loads(out.getvalue())
        self.assertEqual(data["total"], 1)
        self.assertIn("lockfile", data["items"][0]["excerpt"])

    def test_recall_ranks_by_term_coverage_and_respects_days_cutoff(self):
        (self.root / "recent.jsonl").write_text("\n".join([
            json.dumps({"role": "user", "content": "Let us inspect webhook signature verification"}),
            json.dumps({"role": "user", "content": "Fix webhook timeout and signature replay check"}),
        ]) + "\n", encoding="utf-8")
        old_file = self.root / "old.txt"
        old_file.write_text("webhook signature timeout from months ago\n", encoding="utf-8")
        old_ts = time.time() - 40 * 86400
        os.utime(old_file, (old_ts, old_ts))

        out = io.StringIO()
        code = tm.main(["recall", "--dir", str(self.root), "--query", "webhook signature timeout",
                        "--days", "30", "--json"], out)
        self.assertEqual(code, 0, out.getvalue())
        data = json.loads(out.getvalue())
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["items"][0]["matched_terms"], 3)
        self.assertIn("replay", data["items"][0]["excerpt"])
        self.assertFalse(any("old.txt" in item["path"] for item in data["items"]))

    def test_recall_zero_matches_and_error_exit_codes(self):
        (self.root / "a.txt").write_text("hello world\n", encoding="utf-8")
        out = io.StringIO()
        self.assertEqual(tm.main(["recall", "--dir", str(self.root), "--query", "nonexistent"], out), 0)
        self.assertIn("0 match(es)", out.getvalue())

        with mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(tm.main(["recall", "--dir", str(self.root), "--query", "   "]), 1)
            self.assertEqual(tm.main(["interventions", "--dir", str(self.root), "--days", "0"]), 1)
            self.assertEqual(tm.main(["interventions", "--dir", str(self.root / "missing")]), 2)


if __name__ == "__main__":
    unittest.main()
