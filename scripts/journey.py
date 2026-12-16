"""Record a trusted verifier's results or compare them with a plan. Report only."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import calibrate
import claim
import secrets_guard


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def clean_head(folder):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=folder, stderr=subprocess.PIPE,
                                       timeout=30, text=True).strip()
    if git("status", "--porcelain", "--untracked-files=all", "--ignored", "--ignore-submodules=none"):
        raise ValueError("dirty checkout")
    return git("rev-parse", "HEAD")


def validate(plan, results):
    criteria = plan["criteria"]
    if not isinstance(criteria, list) or not criteria or not isinstance(results, list):
        raise ValueError("missing evidence")
    if len(criteria) != len(results) or len({x["id"] for x in criteria}) != len(criteria):
        raise ValueError("criterion count")
    for item, row in zip(criteria, results):
        if not all(isinstance(item[k], str) and item[k].strip() for k in ("id", "scenario", "expected")):
            raise ValueError("empty criterion")
        if set(row) != {"id", "scenario", "observed", "assertions", "passed"}:
            raise ValueError("unexpected fields")
        if (item["id"] != row["id"] or item["scenario"] != row["scenario"]
                or type(row["assertions"]) is not int or row["assertions"] < 1
                or type(row["passed"]) is not bool or not isinstance(row["observed"], str)):
            raise ValueError("unmatched scenario")
    return all(r["passed"] and r["observed"] == c["expected"] for c, r in zip(criteria, results))


def record(plan, folder, receipt, plan_path):
    folder = Path(folder).resolve()
    root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], cwd=folder,
                                        stderr=subprocess.PIPE, timeout=30, text=True).strip()).resolve()
    path = Path(plan["verifier"])
    if folder != root or not path.is_absolute() or any(
            p.resolve().is_relative_to(root) for p in (path, receipt, plan_path)):
        raise ValueError("use the repo root and external evidence paths")
    script = path.read_bytes()
    if hashlib.sha256(script).hexdigest() != plan["sha256"]:
        raise ValueError("verifier changed")
    head = clean_head(folder)
    if plan["commit"] != head:
        raise ValueError("plan is for a different checkout")
    with tempfile.TemporaryDirectory() as tmp:
        run = calibrate.verifier(script, folder, tmp)
    if run.returncode not in (0, 1) or clean_head(folder) != head:
        raise ValueError("blocked or changed tree")
    results = json.loads(run.stdout)
    validate(plan, results)
    data = dict(sha=head, ticket=plan["ticket"], environment=plan["environment"],
                plan=digest(plan), ignored_files="clean", at=claim.stamp(claim.now()), results=results, exit=run.returncode)
    data["digest"] = digest(data)
    content = json.dumps(data, indent=2)
    if secrets_guard.redact(content) != content:
        raise ValueError("sensitive output")
    with receipt.open("x") as stream:
        stream.write(content + "\n")
    return head


def check(plan, receipt, sha):
    data = json.loads(Path(receipt).read_bytes())
    if not isinstance(data, dict):
        raise ValueError("invalid receipt")
    signature = data.pop("digest")
    if (not Path(plan["verifier"]).is_absolute() or not re.fullmatch("[0-9a-f]{64}", plan["sha256"])
            or data.get("ignored_files") != "clean" or digest(data) != signature or data["plan"] != digest(plan)
            or not re.fullmatch("[0-9a-f]{40}", sha) or data["sha"] != sha or plan["commit"] != sha
            or data["ticket"] != plan["ticket"] or data["environment"] != plan["environment"]):
        raise ValueError("stale evidence")
    return validate(plan, data["results"]) and type(data["exit"]) is int and data["exit"] == 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["run", "check"])
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--sha")
    parser.add_argument("--repo-dir")
    a = parser.parse_args(argv)
    try:
        plan = json.loads(a.plan.read_bytes())
        if not all(isinstance(plan[k], str) and plan[k].strip() for k in ("ticket", "environment")):
            raise ValueError("missing context")
        if a.action == "run":
            if not a.repo_dir or a.receipt.exists():
                raise ValueError("need repo and fresh receipt")
            a.sha = record(plan, a.repo_dir, a.receipt, a.plan)
        passed = check(plan, a.receipt, a.sha)
        print("journey report:", "PASS" if passed else "FAIL", a.sha)
        return 0 if passed else 1
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, subprocess.SubprocessError):
        print("journey report: BLOCKED (check plan, checkout, verifier and receipt)")
        return 2


if __name__ == "__main__":
    sys.exit(main())
