"""Tests for scripts/install_skills.py."""
import io
import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import install_skills as isk  # noqa: E402


class InstallSkillsTest(unittest.TestCase):
    def test_links_skips_user_owned_and_uninstalls_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = pathlib.Path(tmp) / "skills"
            dest.mkdir()
            user_dir = dest / "feature"
            user_dir.mkdir()
            (user_dir / "SKILL.md").write_text("user customized\n")
            ext_src = pathlib.Path(tmp) / "external"
            ext_src.mkdir()
            (dest / "bugfix").symlink_to(ext_src)

            out = io.StringIO()
            self.assertEqual(isk.main(["--dest", str(dest)], out), 0, out.getvalue())
            self.assertIn("SKIPPED (user-owned)", out.getvalue())
            self.assertIn("SKIPPED (external symlink)", out.getvalue())
            self.assertTrue((dest / "grill-me").is_symlink())
            self.assertTrue((dest / "arena").is_symlink())

            out2 = io.StringIO()
            self.assertEqual(isk.main(["--dest", str(dest), "--uninstall"], out2), 0, out2.getvalue())
            self.assertFalse((dest / "grill-me").exists())
            self.assertTrue(user_dir.exists())
            self.assertTrue((dest / "bugfix").is_symlink())

    def test_antigravity_target_points_to_gemini_config_skills(self):
        self.assertEqual(isk.TARGETS["antigravity"], pathlib.Path.home() / ".gemini" / "config" / "skills")


if __name__ == "__main__":
    unittest.main()
