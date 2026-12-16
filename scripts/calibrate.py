"""Replay a pinned behavioral check. See schemas/evidence.md."""
import argparse
import collections
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claim
import eval_golden as golden


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def selection(paths):
    require(isinstance(paths, list) and paths, "expected paths")
    result = []
    for value in paths:
        require(isinstance(value, str) and value and value == value.strip()
                and not value.startswith("/") and chr(92) not in value
                and all(part not in ("", ".", "..") for part in value.split("/")), "invalid selection")
        result.append(Path(unicodedata.normalize("NFC", value.casefold())))
    return result


def spec(task):
    require(claim.TICKET.fullmatch(task), "bad task")
    manifest = golden.load_manifests(task)[task]
    root = golden.overlay_path() / "golden"
    pin = json.loads((root / (task + ".pin")).read_bytes())
    script = (root / (task + ".py")).read_bytes()
    require(digest(script) == pin["sha256"], "checker changed")
    require(pin["files"] and pin["fixtures"] and pin["failure"], "empty check")
    sources, fixtures = selection(pin["files"]), selection(pin["fixtures"])
    for src in sources:
        for fixture in fixtures:
            require(not src.is_relative_to(fixture) and not fixture.is_relative_to(src),
                    "overlapping source and fixture selections")
    key = digest(json.dumps(["external-v3", sys.version, manifest, pin], sort_keys=True).encode())
    return manifest["base_sha"], pin, script, key


def git(repo, *args):
    return subprocess.check_output(["git", "--literal-pathspecs", *args], cwd=repo,
                                   stderr=subprocess.PIPE, timeout=60)


def extract(repo, root, rev, paths):
    require(re.fullmatch("[a-f0-9]{40}", rev), "bad revision")
    require(git(repo, "cat-file", "-t", rev).strip() == b"commit", "expected commit")
    require(isinstance(paths, list), "expected paths")
    for path in paths:
        require(path and not Path(path).is_absolute() and ".." not in Path(path).parts, "bad path")
        tree = git(repo, "ls-tree", "-rz", rev, "--", path)
        require(tree, "missing path")
        for entry in tree.rstrip(b"\0").split(b"\0"):
            meta, name = entry.split(b"\t", 1)
            mode, kind, oid = meta.split()
            require(mode in (b"100644", b"100755") and kind == b"blob", "expected regular file")
            dest = root / name.decode()
            require(dest.resolve().is_relative_to(root), "outside snapshot")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(git(repo, "cat-file", "blob", oid.decode()))
            dest.chmod(0o700 if mode == b"100755" else 0o600)


def verifier(script, snapshot, workdir):
    require(sys.version_info >= (3, 11), "verifiers require Python 3.11+")
    return subprocess.run([sys.executable, "-I", "-P", "-B", "-", str(snapshot)], input=script,
                          cwd=workdir, capture_output=True, timeout=600,
                          env=golden.scrubbed_env(workdir))


def exercise(repo, rev, pin, script):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve() / "src"
        root.mkdir()
        extract(repo, root, rev, pin["files"])
        extract(repo, root, pin["reference"], pin["fixtures"])
        result = verifier(script, root, tmp)
        if result.returncode == 2:
            raise claim.Blocked("verifier unavailable")
        require(result.returncode == 0, "checker failed")
        data = json.loads(result.stdout)
        count, failures = data["tests"], data["failed"]
        require(type(count) is int and count > 0 and isinstance(failures, list)
                and len(failures) <= count and all(isinstance(x, str) and x for x in failures),
                "invalid assertion counts")
        return count, failures


def log_path():
    return golden.overlay_path() / "state" / "calibration.jsonl"


def history():
    path = log_path()
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def report():
    current = {}
    for path in (golden.overlay_path() / "golden").glob("*.pin"):
        try:
            current[path.stem] = spec(path.stem)[3]
        except (OSError, ValueError, TypeError, KeyError, claim.Refused, claim.Blocked):
            continue
    groups = collections.defaultdict(list)
    calibrated = set()
    folder = log_path().parent
    rows = []
    if folder.exists():
        with claim.Lock(folder, name=".calibration.lock", label="calibration"):
            rows = history()
    for row in rows:
        task = row["task"]
        if row["key"] != current.get(task):
            continue
        calibrated.add(task)
        if "candidate" in row:
            groups[task, row["model"], row["variant"], row["kit"]].append(row)
    result = []
    for (task, model, variant, kit), runs in groups.items():
        first = [x for x in runs if x["attempt"] == 1]
        require(first, "missing first attempt in calibration log")
        result.append(dict(task=task, model=model, variant=variant, kit=kit, trials=len(first),
                           pass_at_1=sum(x["passed"] for x in first) / len(first),
                           retries=len(runs) - len(first), failures=sum(not x["passed"] for x in runs),
                           seconds=sum(x["seconds"] for x in runs) if all(x["seconds"] is not None for x in runs) else None,
                           cost=sum(x["cost"] for x in runs) if all(x["cost"] is not None for x in runs) else None))
    return dict(calibrated=sorted(calibrated), groups=result)


def run(a):
    base, pin, script, key = spec(a.task)
    repo = Path(a.repo_dir).resolve()
    before, failed = exercise(repo, base, pin, script)
    require(pin["failure"] in failed, "base missed expected failure")
    count, failed = exercise(repo, pin["reference"], pin, script)
    require(not failed and before == count, "reference failed or coverage changed")
    row = dict(task=a.task, key=key, tests=count, base_failure=pin["failure"], at=claim.stamp(claim.now()), base=base,
               reference=pin["reference"], checker=pin["sha256"])
    if a.candidate is None:
        require(all(x is None for x in (a.trial, a.variant, a.model, a.seconds, a.cost)), "need candidate")
    if a.candidate is not None:
        labels = (a.model, a.variant, a.trial)
        require(all(x and claim.TICKET.fullmatch(x) for x in labels), "need model, variant and trial IDs")
        require(a.cost is None or (math.isfinite(a.cost) and a.cost >= 0), "invalid cost")
        require(a.seconds is None or (math.isfinite(a.seconds) and a.seconds >= 0), "invalid duration")
        folder = Path(__file__).resolve().parent
        kit = git(folder, "rev-parse", "HEAD").decode().strip()
        if git(folder, "status", "--porcelain"):
            kit += "-dirty"
        require(re.fullmatch("[a-f0-9]{40}", a.candidate), "bad candidate")
        require(git(repo, "merge-base", base, a.candidate).decode().strip() == base, "unrelated candidate")
        start = time.monotonic()
        try:
            actual, failures = exercise(repo, a.candidate, pin, script)
            if actual != count:
                row["reason"] = "coverage changed"
            elif failures:
                row["reason"] = "assertion failure"
        except (ValueError, KeyError, TypeError) as exc:
            row["reason"] = "candidate check failed: " + type(exc).__name__
        row.update(model=a.model, variant=a.variant, trial=a.trial, candidate=a.candidate,
                   kit=kit, cost=a.cost, seconds=a.seconds, passed="reason" not in row,
                   check_seconds=round(time.monotonic() - start, 3))
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with claim.Lock(path.parent, name=".calibration.lock", label="calibration"):
        if a.candidate:
            fields = ("key", "model", "variant", "trial", "kit")
            row["attempt"] = 1 + sum(all(old.get(k) == row[k] for k in fields) for old in history())
        with path.open("a") as out:
            out.write(json.dumps(row) + "\n")
    print(json.dumps(row))
    return 0 if row.get("passed", True) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("report")
    p = sub.add_parser("run")
    for name in ("task", "repo-dir"):
        p.add_argument("--" + name, required=True)
    for name in ("model", "variant", "trial", "candidate"):
        p.add_argument("--" + name)
    for name in ("cost", "seconds"):
        p.add_argument("--" + name, type=float)
    a = parser.parse_args(argv)
    try:
        if a.action == "report":
            print(json.dumps(report(), indent=2))
            return 0
        return run(a)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError,
            claim.Blocked, claim.Refused) as exc:
        print("calibration BLOCKED", type(exc).__name__, str(exc) if type(exc) is ValueError else "")
        return 2


if __name__ == "__main__":
    sys.exit(main())
