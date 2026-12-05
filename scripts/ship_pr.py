#!/usr/bin/env python3
"""ship-pr: verify, gate-check, push feature branch, open/update PR, and link review log.

  ship_pr.py --repo OWNER/NAME --repo-dir DIR --branch B --base REF --tier T0|T1|T2|T3
             --title TITLE --body-file FILE [--verify-cmd CMD] [--holder H]
             [--reversibility two-way|one-way] [--no-auto-merge]
             [--allow PATH ...] [--allow-protected ID] [--dry-run]

Exit 0 PASS. Exit 1 REFUSED/FAIL. Exit 2 BLOCKED.
"""
import argparse
import io
import json
import pathlib
import shlex
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import dep_check as dc  # noqa: E402
import foundry_gate as fg  # noqa: E402
import review_log as rl  # noqa: E402
import secrets_guard as sg  # noqa: E402
import test_integrity as ti  # noqa: E402
from claim import Blocked, Refused  # noqa: E402


AUTO_MERGE_TIERS = ("T0", "T1", "T2")


def short_base(ref):
    for prefix in ("refs/remotes/origin/", "refs/heads/"):
        if ref.startswith(prefix):
            return ref[len(prefix):]
    return ref


def should_auto_merge(a):
    return not a.no_auto_merge and a.tier in AUTO_MERGE_TIERS and a.reversibility == "two-way"


def run_cmd(cmd, cwd, timeout=600):
    try:
        return subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Blocked(f"command {cmd[0]!r} failed to run: {exc}")


def run_verify(folder, verify_cmd):
    if not verify_cmd:
        return
    if verify_cmd == "auto":
        vpath = folder / "scripts" / "verify.py"
        if not vpath.is_file():
            return
        cmd = [sys.executable, str(vpath)]
    else:
        cmd = shlex.split(verify_cmd)
    done = run_cmd(cmd, folder)
    if done.returncode != 0:
        tail = "\n".join((done.stdout + "\n" + done.stderr).strip().splitlines()[-20:])
        raise Refused(f"verify failed (exit {done.returncode}):\n{tail}")


def has_review_for_sha(repo, sha):
    try:
        path = rl.log_path()
    except Blocked:
        return False
    rows, _ = rl.read_minimal(path)
    return any(r["_repo"] == repo and r["_sha"] == sha for r in rows)


def ship(a, out):
    folder = fg.repo_dir_of(a.repo_dir)
    if not pathlib.Path(a.body_file).is_file():
        raise Blocked(f"body file not found: {a.body_file}")
    cur = fg.git(folder, "symbolic-ref", "--quiet", "--short", "HEAD")
    if cur is None or cur.decode().strip() != a.branch:
        actual = cur.decode().strip() if cur else "(detached)"
        raise Refused(f"checkout branch {actual!r} does not match --branch {a.branch!r}")
    head_bytes = fg.git(folder, "rev-parse", "HEAD")
    if head_bytes is None:
        raise Blocked("cannot resolve HEAD")
    head = head_bytes.decode().strip()
    if not fg.SHA.fullmatch(head):
        raise Blocked(f"invalid HEAD sha: {head!r}")

    run_verify(folder, a.verify_cmd)

    secret_findings = sg.scan_diff(str(folder), a.base, head)
    if secret_findings:
        for path_str, ln, rule in secret_findings[:20]:
            print(f"ship-pr: SECRET {path_str}:{ln} {rule}", file=out)
        raise Refused(f"{len(secret_findings)} secret finding(s) in branch diff")

    ti_args = ["check", "--repo-dir", str(folder), "--base", a.base, "--head", head]
    if a.allow_test_deletion:
        ti_args += ["--allow-test-deletion", a.allow_test_deletion]
    ti_out = io.StringIO()
    ti_code = ti.main(ti_args, ti_out)
    out.write(ti_out.getvalue())
    if ti_code != 0:
        return ti_code

    dc_out = io.StringIO()
    dc_code = dc.main(["check", "--repo-dir", str(folder), "--base", a.base, "--head", head,
                       "--tier", a.tier], dc_out)
    out.write(dc_out.getvalue())
    if dc_code != 0:
        return dc_code

    gate_args = ["push", "--repo", a.repo, "--sha", head, "--branch", a.branch,
                 "--repo-dir", str(folder), "--base", a.base, "--tier", a.tier]
    if a.holder:
        gate_args += ["--holder", a.holder]
    for p in a.allow or []:
        gate_args += ["--allow", p]
    if a.allow_protected:
        gate_args += ["--allow-protected", a.allow_protected]
    gate_out = io.StringIO()
    code = fg.main(gate_args, gate_out)
    out.write(gate_out.getvalue())
    if code != 0:
        return code

    base_name = short_base(a.base)
    if a.dry_run:
        mode = "auto-merge" if should_auto_merge(a) else "manual-merge"
        print(f"ship-pr: DRY-RUN would push {a.branch} ({head[:12]}) and open/update PR to {base_name} ({mode})",
              file=out)
        out.flush()
        return 0

    pushed = run_cmd(["git", "push", "-u", "origin", a.branch], folder)
    if pushed.returncode != 0:
        raise Blocked(f"git push failed: {pushed.stderr.strip()}")

    view = run_cmd(["gh", "pr", "view", a.branch, "--repo", a.repo, "--json", "number,url"], folder)
    if view.returncode == 0:
        info = json.loads(view.stdout)
        pr_num = int(info["number"])
        pr_url = info["url"]
        edited = run_cmd(["gh", "pr", "edit", str(pr_num), "--repo", a.repo,
                          "--title", a.title, "--body-file", a.body_file], folder)
        if edited.returncode != 0:
            raise Blocked(f"gh pr edit failed: {edited.stderr.strip()}")
    else:
        created = run_cmd(["gh", "pr", "create", "--repo", a.repo, "--head", a.branch,
                           "--base", base_name, "--title", a.title, "--body-file", a.body_file], folder)
        if created.returncode != 0:
            raise Blocked(f"gh pr create failed: {created.stderr.strip()}")
        pr_url = created.stdout.strip().splitlines()[-1]
        view2 = run_cmd(["gh", "pr", "view", a.branch, "--repo", a.repo, "--json", "number,url"], folder)
        if view2.returncode != 0:
            raise Blocked(f"cannot read created PR number: {view2.stderr.strip()}")
        pr_num = int(json.loads(view2.stdout)["number"])

    if has_review_for_sha(a.repo.strip().lower(), head):
        rl_out = io.StringIO()
        rl_code = rl.main(["set-pr", "--repo", a.repo, "--sha", head, "--pr", str(pr_num)], rl_out)
        out.write(rl_out.getvalue())
        if rl_code != 0:
            return rl_code

    auto_label = "manual"
    if should_auto_merge(a):
        auto = run_cmd(["gh", "pr", "merge", str(pr_num), "--repo", a.repo, "--auto",
                        "--squash", "--delete-branch", "--match-head-commit", head], folder)
        if auto.returncode == 0:
            auto_label = "auto-merge"
        else:
            msg = auto.stderr.strip() or f"exit {auto.returncode}"
            print(f"ship-pr: WARN auto-merge not enabled ({msg})", file=out)

    print(f"ship-pr: PASS PR #{pr_num} {head[:12]} ({auto_label}) -> {pr_url}", file=out)
    out.flush()
    return 0


def parser():
    p = argparse.ArgumentParser(description="Verify, gate-check, push, and open/update a PR.")
    p.add_argument("--repo", required=True)
    p.add_argument("--repo-dir", required=True)
    p.add_argument("--branch", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--tier", required=True, choices=fg.TIERS)
    p.add_argument("--title", required=True)
    p.add_argument("--body-file", required=True)
    p.add_argument("--verify-cmd", default="auto")
    p.add_argument("--holder")
    p.add_argument("--reversibility", default="two-way", choices=("two-way", "one-way"))
    p.add_argument("--no-auto-merge", action="store_true")
    p.add_argument("--allow", action="append")
    p.add_argument("--allow-protected")
    p.add_argument("--allow-test-deletion")
    p.add_argument("--dry-run", action="store_true")
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        return ship(a, out)
    except Refused as exc:
        print(f"ship-pr: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"ship-pr: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"ship-pr: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
