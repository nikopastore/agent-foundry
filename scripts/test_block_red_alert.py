"""Tests for hooks/block-red-alert.py."""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HOOK = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "block-red-alert.py"
GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
GIT_ENV.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


class BlockRedAlertTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True, capture_output=True, env=GIT_ENV)
        self.overlay = self.root / "overlay"
        self.overlay.mkdir()
        (self.overlay / "protected-paths.json").write_text(json.dumps({
            "protected": [".github/workflows/**", "hooks/**", "scripts/verify.py"],
            "protectedAbsolute": [str(self.root / "home-claude" / "settings*.json")],
            "tier3": ["**/payments/**"],
        }))

    def run_hook(self, payload, use_overlay=True):
        stdin = payload if isinstance(payload, str) else json.dumps(payload)
        env = dict(GIT_ENV)
        if use_overlay:
            env["FOUNDRY_OVERLAY"] = str(self.overlay)
        else:
            env.pop("FOUNDRY_OVERLAY", None)
        return subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True, env=env)

    def test_allows_normal_daily_commands(self):
        allowed = [
            "git push -u origin feat/t1-fix",
            "gh pr create --title Fix --body-file /tmp/b.md",
            "gh pr merge 12 --squash --delete-branch",
            "pnpm --filter @riotfan/api test",
            "python3 scripts/ship_pr.py --dry-run",
            "python3 scripts/land_pr.py --dry-run",
            "npx playwright test",
        ]
        for cmd in allowed:
            with self.subTest(cmd=cmd):
                res = self.run_hook({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.repo)})
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_blocks_red_alert_commands(self):
        blocked = [
            "terraform apply -auto-approve",
            "terraform destroy",
            "git push --force origin feat/x",
            "git push -f origin feat/x",
            "git push origin main",
            "git reset --hard HEAD~1",
            "git commit --no-verify -m 'skip'",
            "gh workflow run release.yml -f mode=apply",
            "gh pr merge 5 --admin",
            "pnpm prisma migrate deploy",
            "psql -c 'DROP TABLE users;'",
            "rm -rf /",
        ]
        for cmd in blocked:
            with self.subTest(cmd=cmd):
                res = self.run_hook({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.repo)})
                self.assertEqual(res.returncode, 2, cmd)
                self.assertIn("BLOCKED:", res.stderr)

    def test_blocks_protected_repo_and_absolute_paths_and_symlinks(self):
        bad_repo = self.repo / ".github" / "workflows" / "ci.yml"
        bad_repo.parent.mkdir(parents=True)
        res = self.run_hook({"tool_name": "Write", "tool_input": {"file_path": str(bad_repo)},
                             "cwd": str(self.repo)})
        self.assertEqual(res.returncode, 2, res.stderr)

        link = self.repo / "sneaky.py"
        verify = self.repo / "scripts" / "verify.py"
        verify.parent.mkdir(parents=True)
        verify.write_text("# verify\n")
        link.symlink_to(verify)
        res2 = self.run_hook({"tool_name": "Edit", "tool_input": {"file_path": str(link)},
                              "cwd": str(self.repo)})
        self.assertEqual(res2.returncode, 2, res2.stderr)

        abs_target = self.root / "home-claude" / "settings.json"
        res3 = self.run_hook({"tool_name": "Write", "tool_input": {"file_path": str(abs_target)},
                              "cwd": str(self.repo)})
        self.assertEqual(res3.returncode, 2, res3.stderr)

        ok_target = self.repo / "src" / "app.ts"
        res4 = self.run_hook({"tool_name": "Write", "tool_input": {"file_path": str(ok_target)},
                              "cwd": str(self.repo)})
        self.assertEqual(res4.returncode, 0, res4.stderr)

    def test_bad_json_fails_closed(self):
        res = self.run_hook("not-json")
        self.assertEqual(res.returncode, 2)
        self.assertIn("BLOCKED", res.stderr)


if __name__ == "__main__":
    unittest.main()
