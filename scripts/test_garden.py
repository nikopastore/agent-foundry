"""Tests for scripts/garden.py."""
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
import garden as gd  # noqa: E402


class GardenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.overlay = pathlib.Path(self.tmp.name) / "overlay"
        self.overlay.mkdir()
        env = mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": str(self.overlay)})
        env.start()
        self.addCleanup(env.stop)

    def test_add_cluster_min_count_and_secret_redaction(self):
        fake_tok = "ghp_" + "Z" * 38
        for idx, path in enumerate(("apps/web/a.tsx", "apps/web/b.tsx")):
            out = io.StringIO()
            code = gd.main(["add", "--repo", "acme/shop", "--pattern", "footgun", "--path", path,
                            "--summary", f"useEffect fetch leak {idx} near {fake_tok}",
                            "--constraint", "lint"], out)
            self.assertEqual(code, 0, out.getvalue())
        gd.main(["add", "--repo", "acme/shop", "--pattern", "god-file", "--path", "src/big.ts",
                 "--summary", "file over 1200 lines", "--constraint", "convention"], io.StringIO())

        ls_out = io.StringIO()
        self.assertEqual(gd.main(["list", "--min-count", "2", "--json"], ls_out), 0)
        data = json.loads(ls_out.getvalue())
        self.assertEqual(data["total"], 3)
        self.assertEqual(len(data["clusters"]), 1)
        self.assertEqual(data["clusters"][0]["pattern"], "footgun")
        self.assertEqual(data["clusters"][0]["paths"], ["apps/web/a.tsx", "apps/web/b.tsx"])
        self.assertNotIn(fake_tok, json.dumps(data))
        self.assertIn("[REDACTED:github-token]", json.dumps(data))

        pat_out = io.StringIO()
        self.assertEqual(gd.main(["list", "--pattern", "god-file", "--json"], pat_out), 0)
        self.assertEqual(json.loads(pat_out.getvalue())["clusters"][0]["count"], 1)

    def test_refuses_bad_input_and_blocks_corrupt_log(self):
        with mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(gd.main(["add", "--repo", "acme/shop", "--pattern", "footgun",
                                      "--path", "a.ts", "--summary", "  ", "--constraint", "lint"]), 1)
            self.assertEqual(gd.main(["add", "--repo", "acme/shop", "--pattern", "footgun",
                                      "--path", "a.ts", "--summary", "bad", "--constraint", "lint",
                                      "--ticket", "bad id"]), 1)
            self.assertEqual(gd.main(["list", "--min-count", "0"]), 1)
        (self.overlay / "state").mkdir()
        (self.overlay / "state" / "garden.jsonl").write_text("not json\n", encoding="utf-8")
        with mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(gd.main(["list"]), 2)


if __name__ == "__main__":
    unittest.main()
