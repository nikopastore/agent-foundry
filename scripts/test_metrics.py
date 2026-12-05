"""Tests for scripts/metrics.py."""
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
import friction as fr  # noqa: E402
import metrics  # noqa: E402
import review_log as rl  # noqa: E402


class MetricsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.overlay = pathlib.Path(self.tmp.name) / "overlay"
        (self.overlay / "reviews").mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": str(self.overlay)})
        env.start()
        self.addCleanup(env.stop)

    def test_computes_approval_rate_rounds_and_friction(self):
        sha1, sha2 = "a" * 40, "b" * 40
        rl.main(["add", "--repo", "acme/shop", "--branch", "feat/1", "--sha", sha1, "--tier", "T1",
                 "--round", "1", "--author-family", "one", "--reviewer-family", "two",
                 "--saw", "diff", "--lens", "tests", "--blocker", "0", "--major", "0", "--minor", "0",
                 "--scope", "as_asked", "--outcome", "approve"], io.StringIO())
        rl.main(["add", "--repo", "acme/shop", "--branch", "feat/2", "--sha", sha2, "--tier", "T2",
                 "--round", "1", "--author-family", "one", "--reviewer-family", "two",
                 "--saw", "diff", "--lens", "security", "--blocker", "0", "--major", "1", "--minor", "0",
                 "--mistake", "no-tests", "--mistake", "tautological-test", "--mistake", "scope-creep",
                 "--scope", "as_asked", "--outcome", "changes"], io.StringIO())
        rl.main(["add", "--repo", "acme/shop", "--branch", "feat/2", "--sha", sha2, "--tier", "T2",
                 "--round", "2", "--author-family", "one", "--reviewer-family", "two",
                 "--saw", "diff", "--lens", "security", "--blocker", "0", "--major", "0", "--minor", "0",
                 "--scope", "as_asked", "--outcome", "approve"], io.StringIO())
        fr.main(["add", "--repo", "acme/shop", "--category", "tool", "--path", "scripts/x.py",
                 "--summary", "slow", "--repro", "run x"], io.StringIO())

        out = io.StringIO()
        self.assertEqual(metrics.main(["--repo", "acme/shop", "--json"], out), 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["reviews_total"], 3)
        self.assertEqual(data["first_pass_approval_rate"], 0.5)
        self.assertEqual(data["mean_rounds_by_tier"], {"T1": 1.0, "T2": 2.0})
        self.assertEqual(data["friction_total"], 1)
        self.assertEqual(data["friction_hotspots"][0]["path"], "scripts/x.py")
        self.assertEqual(data["top_mistakes"][0], {"code": "no-tests", "count": 1})

    def test_refuses_unknown_mistake_code(self):
        with mock.patch("sys.stderr", new=io.StringIO()):
            code = rl.main(["add", "--repo", "acme/shop", "--branch", "feat/3", "--sha", "e" * 40,
                            "--tier", "T1", "--round", "1", "--author-family", "one",
                            "--reviewer-family", "two", "--saw", "diff", "--blocker", "0",
                            "--major", "1", "--minor", "0", "--mistake", "not-a-real-code",
                            "--scope", "as_asked", "--outcome", "changes"], io.StringIO())
        self.assertEqual(code, 1)

    def test_empty_overlay_returns_zero(self):
        out = io.StringIO()
        self.assertEqual(metrics.main([], out), 0)
        self.assertIn("0 reviews", out.getvalue())

    def test_handles_legacy_list_or_null_findings_lenses_and_round(self):
        rev = self.overlay / "reviews" / "reviews.jsonl"
        rev.write_text("\n".join([
            json.dumps({"at": "2026-11-20T00:00:00Z", "repo": "acme/shop", "branch": "feat/old1",
                        "sha": "c" * 40, "tier": "T2", "round": 1, "lenses": None,
                        "findings": None, "outcome": "approve"}),
            json.dumps({"at": "2026-11-20T00:00:00Z", "repo": "acme/shop", "branch": "feat/old2",
                        "sha": "d" * 40, "tier": "T2", "round": None, "lenses": ["tests"],
                        "findings": ["missing test"], "outcome": "changes"}),
        ]) + "\n", encoding="utf-8")
        out = io.StringIO()
        self.assertEqual(metrics.main(["--json"], out), 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["reviews_total"], 2)
        self.assertEqual(data["findings"], {"blocker": 0, "major": 0, "minor": 0})
        self.assertEqual(data["mean_rounds_by_tier"], {"T2": 1.0})


if __name__ == "__main__":
    unittest.main()
