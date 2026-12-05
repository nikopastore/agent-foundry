#!/usr/bin/env python3
"""eval-golden: validate golden task manifests, score agent runs, and report pass@1.

  eval_golden.py check [--task ID]
  eval_golden.py score --task ID --repo-dir DIR --pass-at-1 true|false --rounds N [--notes TEXT]
  eval_golden.py report [--json]

Manifests live in $FOUNDRY_OVERLAY/golden/*.json. Results append to $FOUNDRY_OVERLAY/state/evals.jsonl.
Exit 0 PASS. Exit 1 FAIL/REFUSED. Exit 2 BLOCKED.
"""
import argparse
import collections
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import acceptance  # noqa: E402
import claim  # noqa: E402
import foundry_gate as fg  # noqa: E402
from claim import Blocked, Refused  # noqa: E402

REQUIRED = ("id", "repo", "base_sha", "ticket", "tier", "acceptance_file", "verify_cmd")


def overlay_path():
    overlay = os.environ.get("FOUNDRY_OVERLAY")
    if not overlay:
        raise Blocked("FOUNDRY_OVERLAY is not set")
    return pathlib.Path(overlay)


def load_manifests(task_id=None):
    folder = overlay_path() / "golden"
    if not folder.is_dir():
        raise Blocked(f"golden folder does not exist: {folder}")
    files = sorted(folder.glob("*.json"))
    if not files:
        raise Blocked(f"no golden task manifests in {folder}")
    out = {}
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise Blocked(f"invalid golden manifest {path}: {exc}")
        if not isinstance(data, dict):
            raise Blocked(f"{path} must be a JSON object")
        for key in REQUIRED:
            val = data.get(key)
            if not isinstance(val, str) or not val.strip():
                raise Refused(f"{path.name}: missing or empty {key!r}")
        if not fg.SHA.fullmatch(data["base_sha"]):
            raise Refused(f"{path.name}: base_sha must be 40-hex lower case")
        if data["tier"] not in fg.TIERS:
            raise Refused(f"{path.name}: invalid tier {data['tier']!r}")
        claim.norm_repo(data["repo"])
        out[data["id"]] = data
    if task_id:
        if task_id not in out:
            raise Refused(f"unknown golden task id: {task_id!r}")
        return {task_id: out[task_id]}
    return out


def cmd_check(a, out):
    manifests = load_manifests(a.task)
    print(f"eval-golden: PASS {len(manifests)} golden manifests valid", file=out)
    out.flush()
    return 0


def scrubbed_env(home_dir):
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home_dir),
        "LANG": "C.UTF-8",
        "CI": "1",
        "NODE_ENV": "test",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def split_and_commands(cmd_str):
    tokens = shlex.split(cmd_str)
    if not tokens:
        raise Refused("command cannot be empty")
    cmds, cur = [], []
    for tok in tokens:
        if tok == "&&":
            if not cur:
                raise Refused(f"empty segment around '&&' in {cmd_str!r}")
            cmds.append(cur)
            cur = []
        else:
            cur.append(tok)
    if not cur:
        raise Refused(f"trailing '&&' in {cmd_str!r}")
    cmds.append(cur)
    return cmds


def run_step(cmd_str, cwd):
    cmds = split_and_commands(cmd_str)
    with tempfile.TemporaryDirectory(prefix="eval-golden-home-") as fake_home:
        env = scrubbed_env(fake_home)
        for cmd in cmds:
            try:
                done = subprocess.run(
                    cmd, cwd=cwd, env=env,
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600, check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise Blocked(f"cannot run {cmd_str!r}: {exc}")
            if done.returncode != 0:
                return False
    return True


def cmd_score(a, out):
    manifest = load_manifests(a.task)[a.task]
    repo_dir = fg.repo_dir_of(a.repo_dir)
    if a.rounds < 1:
        raise Refused("--rounds must be >= 1")
    acc_path = pathlib.Path(manifest["acceptance_file"])
    if not acc_path.is_absolute():
        acc_path = repo_dir / acc_path
    try:
        acc = acceptance.load(str(acc_path))
    except acceptance.Invalid as exc:
        raise Blocked(f"acceptance invalid: {exc}")
    acc_ok = all(i["state"] != "open" for i in acc["items"])
    verify_ok = run_step(manifest["verify_cmd"], repo_dir)
    held_cmd = manifest.get("held_out_cmd")
    held_ok = run_step(held_cmd, repo_dir) if held_cmd else True
    passed = bool(acc_ok and verify_ok and held_ok)
    row = {
        "at": claim.stamp(claim.now()),
        "task": a.task,
        "repo": claim.norm_repo(manifest["repo"]),
        "tier": manifest["tier"],
        "pass_at_1": a.pass_at_1 == "true" and passed,
        "passed": passed,
        "rounds": a.rounds,
        "verify_ok": verify_ok,
        "held_out_ok": held_ok,
        "acceptance_ok": acc_ok,
        "notes": (a.notes or "").strip(),
    }
    state_dir = overlay_path() / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    eval_file = state_dir / "evals.jsonl"
    with claim.Lock(state_dir, name=".evals.lock", label="evals lock"):
        with open(eval_file, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
    word = "PASS" if passed else "FAIL"
    print(f"eval-golden: {word} {a.task} ({manifest['tier']}) rounds={a.rounds}", file=out)
    out.flush()
    return 0 if passed else 1


def cmd_report(a, out):
    eval_file = overlay_path() / "state" / "evals.jsonl"
    rows = []
    if eval_file.exists():
        for n, line in enumerate(eval_file.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError as exc:
                raise Blocked(f"corrupt eval line {n}: {exc}")
    total = len(rows)
    p1 = sum(1 for r in rows if r.get("pass_at_1"))
    by_tier = collections.defaultdict(list)
    for r in rows:
        by_tier[r.get("tier", "unknown")].append(r.get("rounds", 1))
    summary = {
        "total": total,
        "pass_at_1_rate": round(p1 / total, 4) if total else None,
        "mean_rounds_by_tier": {t: round(sum(v) / len(v), 2) for t, v in sorted(by_tier.items())},
    }
    if a.json:
        print(json.dumps(summary, indent=2), file=out)
    else:
        rate = f"{summary['pass_at_1_rate'] * 100:.1f}%" if summary["pass_at_1_rate"] is not None else "n/a"
        print(f"eval-golden: {total} runs · pass@1: {rate}", file=out)
    out.flush()
    return 0


def parser():
    p = argparse.ArgumentParser(description="Validate and score golden eval tasks.")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--task")
    s = sub.add_parser("score")
    s.add_argument("--task", required=True)
    s.add_argument("--repo-dir", required=True)
    s.add_argument("--pass-at-1", required=True, choices=("true", "false"))
    s.add_argument("--rounds", required=True, type=int)
    s.add_argument("--notes")
    r = sub.add_parser("report")
    r.add_argument("--json", action="store_true")
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        if a.cmd == "check":
            return cmd_check(a, out)
        if a.cmd == "score":
            return cmd_score(a, out)
        return cmd_report(a, out)
    except Refused as exc:
        print(f"eval-golden: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"eval-golden: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"eval-golden: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
