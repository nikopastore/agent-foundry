#!/usr/bin/env python3
"""Tests for scripts/init_overlay.py."""

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import init_overlay


class InitOverlayTests(unittest.TestCase):
    def test_scaffold_copies_templates_and_preserves_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "my-overlay"
            out = io.StringIO()
            code = init_overlay.main(["--overlay", str(target)], stdout=out)
            self.assertEqual(code, 0)
            self.assertTrue((target / "protected-paths.json").is_file())
            self.assertTrue((target / "routing-table.md").is_file())
            self.assertTrue((target / "memory-policy.md").is_file())
            self.assertTrue((target / "product-register.md").is_file())
            self.assertTrue((target / "trackers.md").is_file())
            self.assertTrue((target / "golden" / "README.md").is_file())
            self.assertTrue((target / "state").is_dir())
            self.assertTrue((target / "reviews").is_dir())

            custom = target / "routing-table.md"
            custom.write_text("# Custom routing\n", encoding="utf-8")

            out2 = io.StringIO()
            code2 = init_overlay.main(["--overlay", str(target)], stdout=out2)
            self.assertEqual(code2, 0)
            self.assertEqual(custom.read_text(encoding="utf-8"), "# Custom routing\n")

            out3 = io.StringIO()
            code3 = init_overlay.main(["--overlay", str(target), "--force"], stdout=out3)
            self.assertEqual(code3, 0)
            self.assertNotEqual(custom.read_text(encoding="utf-8"), "# Custom routing\n")

    def test_refuses_overlay_inside_repo_root(self):
        inside = init_overlay.REPO_ROOT / "private-overlay-test"
        err = io.StringIO()
        code = init_overlay.main(["--overlay", str(inside)], stdout=io.StringIO(), stderr=err)
        self.assertEqual(code, 2)
        self.assertIn("refusing to scaffold private overlay inside", err.getvalue())
        self.assertFalse(inside.exists())

    def test_print_hooks_resolves_repo_root(self):
        out = io.StringIO()
        code = init_overlay.main(["--print-hooks"], stdout=out)
        self.assertEqual(code, 0)
        parsed = json.loads(out.getvalue())
        cmd = parsed["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertNotIn("/ABSOLUTE/PATH/TO/", cmd)
        self.assertIn(str(init_overlay.REPO_ROOT), cmd)

    def test_detect_emits_valid_json(self):
        out = io.StringIO()
        code = init_overlay.main(["--detect", "--json"], stdout=out)
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["repo_root"], str(init_overlay.REPO_ROOT))
        self.assertIn("tools_found", data)
        self.assertIn("skill_dirs_present", data)


if __name__ == "__main__":
    unittest.main()
