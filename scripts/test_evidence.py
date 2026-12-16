import hashlib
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
import calibrate
import garden
import install_skills
import journey
import land_pr


class Evidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        env = patch.dict(os.environ, FOUNDRY_OVERLAY=tmp.name, GIT_AUTHOR_NAME="test",
                         GIT_COMMITTER_NAME="test", GIT_AUTHOR_EMAIL="t@example.invalid",
                         GIT_COMMITTER_EMAIL="t@example.invalid")
        env.start()
        self.addCleanup(env.stop)
        self.git("init", "-q")
        self.base = self.commit("old")
        self.ref = self.commit("new")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def commit(self, value):
        (self.repo / "feature").write_text(value)
        (self.repo / "expected").write_text(value)
        self.git("add", "feature", "expected")
        self.git("commit", "-qm", value)
        return self.git("rev-parse", "HEAD")

    def test_calibration(self):
        folder = self.root / "golden"
        folder.mkdir()
        checker = folder / "demo.py"
        checker.write_text('from pathlib import Path\nimport json, sys\n'
                           'src = Path(sys.argv[1])\nassert not Path.cwd().is_relative_to(src)\n'
                           'value = (src / "feature").read_text()\nassert value != "crash"\n'
                           'ok = value == (src / "expected").read_text()\n'
                           'print(json.dumps({"tests":2 if value=="extra" else 1,"failed":[] if ok else ["changed"]}))\n')
        manifest = dict(id="demo", ticket="T", repo="a/b", base_sha=self.base, tier="T2",
                        acceptance_file="a", verify_cmd="true")
        (folder / "demo.json").write_text(json.dumps(manifest))
        plan = dict(reference=self.ref, files=["feature"], fixtures=["expected"],
                    failure="changed", sha256=hashlib.sha256(checker.read_bytes()).hexdigest())
        pin = folder / "demo.pin"
        pin.write_text(json.dumps(plan))
        args = ["run", "--task", "demo", "--repo-dir", str(self.repo)]
        self.assertEqual(calibrate.main(args), 0)
        for variant, sha, result in [("on", self.base, 1), ("on", self.ref, 0), ("off", self.ref, 0)]:
            self.assertEqual(calibrate.main(args + ["--candidate", sha, "--model", "v1",
                                                    "--variant", variant, "--trial", "one"]), result)
        rows = calibrate.report()
        self.assertEqual(sorted(x["pass_at_1"] for x in rows["groups"]), [0, 1])
        self.assertEqual(sum(x["retries"] for x in rows["groups"]), 1)
        self.assertEqual(calibrate.main(args + ["--candidate", self.ref, "--model", "v2",
                                                "--variant", "on", "--trial", "one"]), 0)
        stats = {(g["model"], g["variant"]): (g["pass_at_1"], g["retries"])
                 for g in calibrate.report()["groups"]}
        self.assertEqual(stats, {("v1", "on"): (0, 1), ("v1", "off"): (1, 0), ("v2", "on"): (1, 0)})
        trial = ["--model", "v1", "--variant", "crash", "--trial", "two"]
        self.assertEqual(calibrate.main(args + trial + ["--candidate", self.commit("crash")]), 1)
        self.assertEqual(calibrate.main(args + trial + ["--candidate", self.ref]), 0)
        group = calibrate.report()["groups"][-1]
        self.assertEqual((group["pass_at_1"], group["failures"], group["retries"]), (0, 1, 1))
        self.assertIsNone(group["cost"])
        measured = ["--model", "v1", "--variant", "measured", "--trial", "one", "--seconds", "4", "--cost", "1.5"]
        for sha, code in [(self.commit("extra"), 1), (self.ref, 0)]:
            self.assertEqual(calibrate.main(args + measured + ["--candidate", sha]), code)
        group = calibrate.report()["groups"][-1]
        self.assertEqual((group["pass_at_1"], group["seconds"], group["cost"]), (0, 8, 3))
        with patch.object(calibrate, "exercise", side_effect=[(1, ["changed"]), (1, []), OSError()]):
            self.assertEqual(calibrate.main(args + measured + ["--candidate", self.ref]), 2)
        self.assertEqual(calibrate.report()["groups"][-1]["retries"], 1)
        self.git("update-index", "--chmod=+x", "feature")
        self.git("commit", "-qm", "executable")
        snapshot = self.root / "snapshot"
        calibrate.extract(self.repo, snapshot, self.git("rev-parse", "HEAD"), ["feature"])
        self.assertTrue((snapshot / "feature").stat().st_mode & 0o100)
        unrelated = self.git("commit-tree", "HEAD^{tree}", "-m", "unrelated")
        self.assertEqual(calibrate.main(args + trial + ["--candidate", unrelated]), 2)
        (self.repo / "link").symlink_to("feature")
        self.git("add", "link")
        self.git("update-index", "--add", "--cacheinfo", "160000," + self.ref + ",sub")
        self.git("commit", "-qm", "special entries")
        for path in ["link", "sub"]:
            with self.assertRaises(ValueError):
                calibrate.extract(self.repo, self.root, self.git("rev-parse", "HEAD"), [path])
        for key, value in [("reference", self.base), ("failure", "wrong"), ("files", ["../outside"])]:
            pin.write_text(json.dumps({**plan, key: value}))
            self.assertEqual(calibrate.main(args), 2)
        pin.write_text(json.dumps(plan))
        for source, fixture in [("src", "src/tests/t.py"), ("src/impl", "src"), ("src", "SRC")]:
            pin.write_text(json.dumps({**plan, "files": [source], "fixtures": [fixture]}))
            with self.assertRaises(ValueError):
                calibrate.spec("demo")
        pin.write_text(json.dumps(plan))
        (folder / "demo.json").write_text(json.dumps({**manifest, "ticket": "different"}))
        self.assertEqual(calibrate.report()["calibrated"], [])
        (folder / "demo.json").write_text(json.dumps(manifest))
        checker.write_text("print('changed')")
        self.assertEqual(calibrate.main(args), 2)
        self.assertEqual(calibrate.report()["calibrated"], [])

    def test_journey(self):
        plan = self.root / "plan.json"
        receipt = self.root / "receipt.json"
        script = self.root / "run.py"
        script.write_text('import json, sys, pathlib\n'
                          'src = pathlib.Path(sys.argv[1])\n'
                          'assert not pathlib.Path.cwd().is_relative_to(src)\n'
                          'value = (src / "feature").read_text()\n'
                          'print(json.dumps([dict(id="A1", scenario="seven", '
                          'observed=value, assertions=1, passed=value=="7")]))')
        (self.repo / "inside.py").write_bytes(script.read_bytes())
        self.git("add", "inside.py")
        (self.repo / ".gitignore").write_text("dist/\n")
        self.git("add", ".gitignore")
        self.commit("7")
        head = self.git("rev-parse", "HEAD")
        data = dict(ticket="T", commit=head, environment="local", verifier=str(script),
                    sha256=hashlib.sha256(script.read_bytes()).hexdigest(),
                    criteria=[dict(id="A1", scenario="seven", expected="7")])
        plan.write_text(json.dumps(data))
        args = ["--plan", str(plan), "--receipt", str(receipt)]
        run = ["run", "--repo-dir", str(self.repo)] + args
        ignored = self.repo / "dist"
        ignored.mkdir()
        (ignored / "old").touch()
        self.assertEqual(journey.main(run), 2)
        self.assertFalse(receipt.exists())
        (ignored / "old").unlink()
        ignored.rmdir()
        self.assertEqual(journey.main(run), 0)
        check = ["check", "--sha", head] + args
        self.assertEqual(journey.main(check), 0)
        self.assertNotEqual(journey.main(["check", "--sha", self.base] + args), 0)
        original = json.loads(receipt.read_text())
        rewritten = dict(original, sha=self.base)
        rewritten.pop("digest")
        rewritten["digest"] = journey.digest(rewritten)
        receipt.write_text(json.dumps(rewritten))
        self.assertEqual(journey.main(["check", "--sha", self.base] + args), 2)
        receipt.write_text(json.dumps(dict(original, digest="bad")))
        self.assertEqual(journey.main(check), 2)
        for change in [dict(scenario="login"), dict(assertions=0), dict(passed=False), dict(observed="4")]:
            modified = {**original, "results": [{**original["results"][0], **change}]}
            modified.pop("digest")
            modified["digest"] = journey.digest(modified)
            receipt.write_text(json.dumps(modified))
            expected = 2 if "scenario" in change or "assertions" in change else 1
            self.assertEqual(journey.main(check), expected)
        receipt.write_text(json.dumps(original))
        self.assertEqual(journey.main(run), 2)
        plan.write_text(json.dumps({**data, "environment": "elsewhere"}))
        self.assertEqual(journey.main(check), 2)
        args = ["--repo", "a/b", "--repo-dir", str(self.repo), "--branch", "feat/a",
                "--tier", "T2", "--base", self.base, "--pr", "1", "--dry-run",
                "--journey-plan", str(plan), "--journey-receipt", str(receipt)]
        no_ticket = args.copy()
        args += ["--ticket", "T"]
        with patch.object(land_pr.fg, "main", return_value=0):
            out = io.StringIO()
            self.assertEqual(land_pr.main(args, out), 0)
            self.assertIn("BLOCKED", out.getvalue())
            plan.write_text(json.dumps(data))
            for status, params in [("PASS", args), ("BLOCKED", args + ["--ticket", "another"]),
                                   ("BLOCKED", no_ticket), ("NOT CHECKED", no_ticket[:-4])]:
                out = io.StringIO()
                self.assertEqual(land_pr.main(params, out), 0)
                self.assertIn(f"journey (report only): {status}", out.getvalue())
            failed = dict(original, exit=1)
            failed.pop("digest")
            failed["digest"] = journey.digest(failed)
            receipt.write_text(json.dumps(failed))
            out = io.StringIO()
            self.assertEqual(land_pr.main(args, out), 0)
            self.assertIn("journey (report only): FAIL", out.getvalue())
        with patch.object(land_pr.fg, "main", return_value=1):
            self.assertEqual(land_pr.main(args, io.StringIO()), 1)
        receipt.unlink()
        failed_script = script.read_text().replace('value=="7"', 'False') + "\nsys.exit(1)\n"
        script.write_text(failed_script)
        plan.write_text(json.dumps({**data, "sha256": hashlib.sha256(script.read_bytes()).hexdigest()}))
        self.assertEqual(journey.main(run), 1)
        self.assertEqual(journey.main(check), 1)
        receipt.unlink()
        script.write_text((self.repo / "inside.py").read_text())
        plan.write_text(json.dumps(data))
        (self.repo / "dirty").touch()
        self.assertEqual(journey.main(run), 2)
        (self.repo / "dirty").unlink()
        inside = self.repo / "inside.py"
        plan.write_text(json.dumps({**data, "verifier": str(inside),
                                    "sha256": hashlib.sha256(inside.read_bytes()).hexdigest()}))
        self.assertEqual(journey.main(run), 2)
        plan.write_text(json.dumps(data))
        success = script.read_text()
        script.write_text(success + "\n")
        self.assertEqual(journey.main(run), 2)
        for body in ["raise SystemExit(1)", "raise SystemExit(2)", "print('[]')",
                     'import sys, pathlib\n(pathlib.Path(sys.argv[1]) / "dirty").touch()\n' + success]:
            script.write_text(body)
            plan.write_text(json.dumps({**data, "sha256": hashlib.sha256(script.read_bytes()).hexdigest()}))
            self.assertEqual(journey.main(run), 2)
            self.assertFalse(receipt.exists())
        self.assertTrue((self.repo / "dirty").exists())
        (self.repo / "dirty").unlink()
        script.write_text('from pathlib import Path\nimport sys\np=Path(sys.argv[1])/"dist"\np.mkdir()\n(p/"old").touch()\n' + success)
        plan.write_text(json.dumps({**data, "sha256": hashlib.sha256(script.read_bytes()).hexdigest()}))
        self.assertEqual(journey.main(run), 2)
        self.assertTrue((ignored / "old").exists())
        self.assertFalse(receipt.exists())

    def test_garden(self):
        args = ["add", "--repo", "a/b", "--pattern", "other", "--path", "p",
                "--constraint", "lint", "--summary", "duplicate"]
        self.assertEqual(garden.main(args), 0)
        self.assertEqual(garden.main(args + ["--event", "clean"]), 1)
        self.assertEqual(garden.main(args + ["--source", "old"]), 1)
        args += ["--correction", "dup"]
        self.assertEqual(garden.main(args + ["--event", "fixed"]), 1)
        for path in ["/absolute", "../outside", "C:/outside", "~/outside"]:
            self.assertEqual(garden.main(args + ["--source", path]), 1)
        self.assertEqual(garden.main(args + ["--event", "seen", "--source", "old",
                                             "--at", "1999-01-01T00:00:00Z"]), 0)
        self.assertEqual(garden.main(args + ["--event", "fixed", "--replacement", "new"]), 0)
        for event in ["clean", "seen"]:
            self.assertEqual(garden.main(args + ["--event", event, "--source", "later", "--at", "2000-01-01T00:00:00Z"]), 0)
        for event in ["seen", "clean"]:
            self.assertEqual(garden.main(args + ["--event", event]), 0)
        self.assertEqual(garden.main(args + ["--pattern", "duplication"]), 1)
        out = io.StringIO()
        garden.main(["list", "--json"], out)
        data = json.loads(out.getvalue())
        self.assertEqual(data["clusters"][0]["count"], 4)
        self.assertEqual(data["corrections"][0], dict(repo="a/b", correction="dup", source="old",
                         replacement="new", opportunities=2, recurrences=1))

        at = ["--at", "2090-01-01T00:00:00Z"]
        for flags in [["--event", "fixed", "--replacement", "second"], ["--event", "clean"],
                      ["--repo", "a/c", "--event", "seen"], ["--correction", "other", "--event", "seen"]]:
            self.assertEqual(garden.main(args + at + flags), 0)
        out = io.StringIO()
        self.assertEqual(garden.main(["list", "--json"], out), 0)
        windows = json.loads(out.getvalue())["corrections"]
        self.assertEqual(len(windows), 3)
        self.assertEqual(windows[0], dict(repo="a/b", correction="dup", source="old",
                                         replacement="second", opportunities=1, recurrences=0))

    def test_install(self):
        self.assertEqual(set(install_skills.TARGETS),
                         {"hermes", "opencode", "cursor", "claude", "codex", "antigravity"})
        self.assertEqual(install_skills.TARGETS["opencode"], Path.home() / ".config/opencode/skills")
        profile = self.root / "profile"
        subprocess.run([sys.executable, install_skills.__file__, "--target", "hermes"],
                       env=dict(os.environ, HERMES_HOME=str(profile)), capture_output=True, check=True)
        self.assertTrue((profile / "skills" / "feature").is_symlink())
        for name in install_skills.TARGETS:
            dest = self.root / name
            dest.mkdir()
            (dest / "garden").mkdir()
            (dest / "feature").symlink_to(self.repo)
            target = patch.dict(install_skills.TARGETS, {name: dest})
            target.start()
            self.addCleanup(target.stop)
            args = ["--target", name]
            for _ in range(2):
                self.assertEqual(install_skills.main(args, io.StringIO()), 0)
                self.assertTrue((dest / "bugfix").is_symlink())
            self.assertEqual(install_skills.main(args + ["--uninstall"], io.StringIO()), 0)
            self.assertTrue((dest / "garden").is_dir())
            self.assertEqual((dest / "feature").resolve(), self.repo)
            self.assertFalse((dest / "bugfix").is_symlink())
