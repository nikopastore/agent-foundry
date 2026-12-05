"""Tests for scripts/acceptance.py. Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts/test_acceptance.py"""
import copy
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parent / "acceptance.py"
GOOD = {"ticket": "T-1", "items": [
    {"id": "A1", "criterion": "c", "test": "t", "state": "done", "evidence": "ran t, 1 passed"},
    {"id": "A2", "criterion": "c", "test": "t", "state": "deferred", "evidence": "owner moved it to T-2"},
]}


class AcceptanceTest(unittest.TestCase):
    def check(self, data, raw=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "acceptance.json"
            path.write_text(raw if raw is not None else json.dumps(data), encoding="utf-8")
            return subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True)

    def changed(self, **fields):
        data = copy.deepcopy(GOOD)
        data["items"][0].update(fields)
        return data

    def assertBlocked(self, result, text):
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("acceptance: BLOCKED: ", result.stderr)
        self.assertIn(text, result.stderr)

    def test_all_closed_exit_zero(self):
        result = self.check(GOOD)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("T-1: 1 done, 1 deferred, 0 open", result.stdout)
        self.assertIn("DEFERRED A2: owner moved it to T-2", result.stdout)

    def test_open_item_exit_one(self):
        result = self.check(self.changed(state="open", evidence=""))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("OPEN A1: c · test: t", result.stdout)

    def test_missing_file_blocked(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "/nonexistent/a.json"], capture_output=True, text=True)
        self.assertBlocked(result, "cannot read")

    def test_no_argument_blocked(self):
        result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
        self.assertBlocked(result, "usage")

    def test_not_json_blocked(self):
        self.assertBlocked(self.check(None, raw="{"), "cannot read")

    def test_empty_items_blocked(self):
        self.assertBlocked(self.check({"ticket": "T-1", "items": []}), "at least one item")

    def test_no_ticket_blocked(self):
        self.assertBlocked(self.check({"items": GOOD["items"]}), "ticket")

    def test_done_without_evidence_blocked(self):
        self.assertBlocked(self.check(self.changed(evidence=" ")), "no evidence")

    def test_deferred_without_reason_blocked(self):
        data = copy.deepcopy(GOOD)
        data["items"][1]["evidence"] = ""
        self.assertBlocked(self.check(data), "no evidence")

    def test_unknown_state_blocked(self):
        self.assertBlocked(self.check(self.changed(state="passed")), "Use one of")

    def test_boolean_state_blocked(self):
        self.assertBlocked(self.check(self.changed(state=True)), "needs a text 'state'")

    def test_empty_test_blocked(self):
        self.assertBlocked(self.check(self.changed(test="")), "empty 'test'")

    def test_empty_id_blocked(self):
        self.assertBlocked(self.check(self.changed(id=" ")), "empty 'id'")

    def test_empty_criterion_blocked(self):
        self.assertBlocked(self.check(self.changed(criterion="")), "empty 'criterion'")

    def test_missing_criterion_blocked(self):
        data = copy.deepcopy(GOOD)
        del data["items"][0]["criterion"]
        self.assertBlocked(self.check(data), "needs a text 'criterion'")

    def test_blank_ticket_blocked(self):
        self.assertBlocked(self.check(dict(GOOD, ticket=" ")), "ticket")

    @unittest.skipUnless(os.path.exists("/dev/full"), "needs /dev/full")
    def test_broken_stdout_exits_two(self):
        with tempfile.TemporaryDirectory() as tmp, open("/dev/full", "w") as full:
            path = pathlib.Path(tmp) / "acceptance.json"
            path.write_text(json.dumps(GOOD), encoding="utf-8")
            done = subprocess.run([sys.executable, str(SCRIPT), str(path)], stdout=full, stderr=subprocess.PIPE, text=True)
        self.assertEqual(done.returncode, 2, done.stderr)

    def test_duplicate_key_blocked(self):
        raw = json.dumps(GOOD)[:-1] + ', "items": []}'
        self.assertBlocked(self.check(None, raw=raw), "appears twice in one object")

    def test_id_with_space_blocked(self):
        self.assertBlocked(self.check(self.changed(id="A1 ")), "starts or ends with a space")

    def test_duplicate_id_blocked(self):
        data = copy.deepcopy(GOOD)
        data["items"][1]["id"] = "A1"
        self.assertBlocked(self.check(data), "appears twice")


if __name__ == "__main__":
    unittest.main()
