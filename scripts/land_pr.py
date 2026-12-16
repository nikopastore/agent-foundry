#!/usr/bin/env python3
"""land-pr: enforce foundry merge gate, verify green CI on exact head, squash-merge, release claim.

  land_pr.py --repo OWNER/NAME --repo-dir DIR --branch B --base REF --pr N --tier T0|T1|T2|T3
             [--reversibility two-way|one-way] [--acceptance FILE] [--owner-approved ID]
             [--ticket ID --holder H] [--dry-run]

Exit 0 PASS. Exit 1 REFUSED. Exit 2 BLOCKED.
"""
import argparse
import io
import json
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import claim  # noqa: E402
import foundry_gate as fg  # noqa: E402
from claim import Blocked, Refused  # noqa: E402


def run_cmd(cmd, cwd, timeout=180):
    try:
        return subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Blocked(f"command {cmd[0]!r} failed to run: {exc}")


def check_ci(folder, repo, pr, head):
    view = run_cmd(["gh", "pr", "view", str(pr), "--repo", repo,
                    "--json", "headRefOid,state,isDraft,mergeStateStatus"], folder)
    if view.returncode != 0:
        raise Blocked(f"gh pr view failed: {view.stderr.strip()}")
    info = json.loads(view.stdout)
    if info.get("state") != "OPEN":
        raise Refused(f"PR #{pr} state is {info.get('state')!r}, not OPEN")
    if info.get("isDraft"):
        raise Refused(f"PR #{pr} is still a draft")
    if info.get("headRefOid") != head:
        raise Refused(f"PR #{pr} remote head {info.get('headRefOid')!r} != local HEAD {head!r}")
    checks = run_cmd(["gh", "pr", "checks", str(pr), "--repo", repo, "--required"], folder)
    if checks.returncode != 0:
        msg = (checks.stdout + "\n" + checks.stderr).strip()
        low = msg.lower()
        if "no required checks" in low:
            return
        if "no checks reported" in low and info.get("mergeStateStatus") == "CLEAN":
            return
        raise Refused(f"required CI checks did not pass on PR #{pr}:\n{msg}")


def land(a, out):
    folder = fg.repo_dir_of(a.repo_dir)
    head_bytes = fg.git(folder, "rev-parse", "HEAD")
    if head_bytes is None:
        raise Blocked("cannot resolve HEAD")
    head = head_bytes.decode().strip()
    if not fg.SHA.fullmatch(head):
        raise Blocked(f"invalid HEAD sha: {head!r}")

    if a.reversibility == "one-way" and not a.owner_approved:
        raise Refused("one-way-door change requires --owner-approved <decision-id>")

    gate_args = ["merge", "--repo", a.repo, "--sha", head, "--repo-dir", str(folder),
                 "--base", a.base, "--branch", a.branch, "--pr", str(a.pr), "--tier", a.tier]
    if a.acceptance:
        gate_args += ["--acceptance", a.acceptance]
    if a.owner_approved:
        gate_args += ["--owner-approved", a.owner_approved]
    gate_out = io.StringIO()
    code = fg.main(gate_args, gate_out)
    out.write(gate_out.getvalue())
    if code != 0:
        return code

    if a.journey_plan or a.journey_receipt or a.tier in ("T2", "T3"):
        status = "NOT CHECKED"
        if a.journey_plan and a.journey_receipt:
            try:
                import journey
                plan = json.loads(pathlib.Path(a.journey_plan).read_bytes())
                if not a.ticket or plan["ticket"] != a.ticket:
                    raise ValueError("wrong ticket")
                status = "PASS" if journey.check(plan, a.journey_receipt, head) else "FAIL"
            except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                status = "BLOCKED"
        print(f"journey (report only): {status} (unsigned, verify provenance)", file=out)
    if a.dry_run:
        print(f"land-pr: DRY-RUN gate passed for PR #{a.pr} ({head[:12]}); would check CI and merge",
              file=out)
        out.flush()
        return 0

    check_ci(folder, a.repo, a.pr, head)
    merged = run_cmd(["gh", "pr", "merge", str(a.pr), "--repo", a.repo, "--squash",
                      "--delete-branch", "--match-head-commit", head], folder)
    if merged.returncode != 0:
        raise Blocked(f"gh pr merge failed: {merged.stderr.strip()}")

    if a.ticket and a.holder:
        cl_out = io.StringIO()
        cl_code = claim.main(["release", "--repo", a.repo, "--ticket", a.ticket,
                              "--holder", a.holder], cl_out)
        out.write(cl_out.getvalue())
        if cl_code != 0:
            return cl_code

    print(f"land-pr: PASS merged PR #{a.pr} ({head[:12]})", file=out)
    out.flush()
    return 0


def parser():
    p = argparse.ArgumentParser(description="Gate-check, verify CI, and squash-merge a PR.")
    p.add_argument("--repo", required=True)
    p.add_argument("--repo-dir", required=True)
    p.add_argument("--branch", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--pr", required=True, type=int)
    p.add_argument("--tier", required=True, choices=fg.TIERS)
    p.add_argument("--reversibility", default="two-way", choices=("two-way", "one-way"))
    p.add_argument("--acceptance")
    p.add_argument("--journey-plan")
    p.add_argument("--journey-receipt")
    p.add_argument("--owner-approved")
    p.add_argument("--ticket")
    p.add_argument("--holder")
    p.add_argument("--dry-run", action="store_true")
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        return land(a, out)
    except Refused as exc:
        print(f"land-pr: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"land-pr: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"land-pr: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
