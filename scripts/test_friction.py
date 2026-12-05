"""Tests for scripts/friction.py."""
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


class FrictionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.overlay = pathlib.Path(self.tmp.name) / "overlay"
        self.overlay.mkdir()
        env = mock.patch.dict(os.environ, {"FOUNDRY_OVERLAY": str(self.overlay)})
        env.start()
        self.addCleanup(env.stop)

    def test_add_and_cluster_list(self):
        for i in range(2):
            out = io.StringIO()
            code = fr.main(["add", "--repo", "acme/shop", "--category", "test",
                            "--path", "scripts/test_x.py", "--summary", f"flaky {i}",
                            "--repro", "python3 -m unittest"], out)
            self.assertEqual(code, 0, out.getvalue())
        fr.main(["add", "--repo", "acme/shop", "--category", "doc",
                 "--path", "README.md", "--summary", "wrong cmd", "--repro", "read"], io.StringIO())
        ls_out = io.StringIO()
        self.assertEqual(fr.main(["list", "--repo", "acme/shop", "--json"], ls_out), 0)
        data = json.loads(ls_out.getvalue())
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["clusters"][0]["count"], 2)
        self.assertEqual(data["clusters"][0]["path"], "scripts/test_x.py")

    def test_refuses_empty_and_blocks_corrupt_log(self):
        with mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(fr.main(["add", "--repo", "acme/shop", "--category", "type",
                                      "--path", "a.ts", "--summary", "  ", "--repro", "x"]), 1)
        (self.overlay / "state").mkdir()
        (self.overlay / "state" / "friction.jsonl").write_text("bad json\n")
        with mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(fr.main(["list"]), 2)


if __name__ == "__main__":
    unittest.main()
