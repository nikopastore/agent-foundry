#!/usr/bin/env python3
"""sample-commits: sample recent commits for post-merge quality audits.

  sample_commits.py --repo-dir DIR [--base REF] [--days N] [--count N] [--seed N] [--json]

Picks the largest-churn commit plus a deterministic random sample within the window.
Exit 0 done. Exit 1 REFUSED (bad args). Exit 2 BLOCKED (invalid repo/base or git failure).
"""
import argparse
import datetime
import json
import pathlib
import random
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import claim  # noqa: E402
import foundry_gate as fg  # noqa: E402
from claim import Blocked, Refused  # noqa: E402

MARKER = "__FOUNDRY_COMMIT__"


def resolve_ref(folder, ref):
    if not ref or not ref.strip() or ref.strip().startswith("-"):
        raise Refused(f"invalid --base ref: {ref!r}")
    out = fg.git(folder, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref.strip()}^{{commit}}")
    if not out or not fg.SHA.fullmatch(out.decode().strip()):
        raise Blocked(f"cannot resolve base commit {ref!r} in {folder}")
    return out.decode().strip()


def read_commits(folder, base_sha, days):
    cutoff = claim.stamp(claim.now() - datetime.timedelta(days=days))
    raw = fg.git(
        folder, "log", "--first-parent", f"--since={cutoff}",
        f"--format={MARKER}%n%H%n%cI%n%s", "--numstat", base_sha,
    )
    if raw is None:
        raise Blocked(f"git log failed in {folder}")
    commits = []
    cur = None
    lines = raw.decode("utf-8", "replace").splitlines()
    i = 0
    while i < len(lines):
        if lines[i] == MARKER:
            if cur is not None:
                commits.append(cur)
            if i + 3 >= len(lines):
                raise Blocked("unexpected git log format")
            cur = {
                "sha": lines[i + 1].strip(),
                "at": lines[i + 2].strip(),
                "subject": lines[i + 3].strip(),
                "files": [],
                "insertions": 0,
                "deletions": 0,
            }
            i += 4
            continue
        if cur is not None and lines[i].strip():
            parts = lines[i].split("\t", 2)
            if len(parts) == 3:
                add_s, del_s, path = parts
                cur["insertions"] += int(add_s) if add_s.isdigit() else 0
                cur["deletions"] += int(del_s) if del_s.isdigit() else 0
                cur["files"].append(path)
        i += 1
    if cur is not None:
        commits.append(cur)
    for c in commits:
        c["files_changed"] = len(c["files"])
        c["churn"] = c["insertions"] + c["deletions"]
    return commits


def pick_sample(commits, count, seed):
    if len(commits) <= count:
        return [dict(c, reason="all") for c in commits]
    largest = max(commits, key=lambda c: (c["churn"], c["files_changed"], c["sha"]))
    rest = [c for c in commits if c["sha"] != largest["sha"]]
    rng = random.Random(seed)
    others = rng.sample(rest, count - 1) if count > 1 else []
    sampled = [dict(largest, reason="largest")] + [dict(c, reason="random") for c in others]
    return sampled


def cmd_sample(a, out):
    folder = fg.repo_dir_of(a.repo_dir)
    base_sha = resolve_ref(folder, a.base)
    commits = read_commits(folder, base_sha, a.days)
    seed = a.seed if a.seed is not None else int(claim.now().strftime("%G%V"))
    sampled = pick_sample(commits, a.count, seed)
    if a.json:
        payload = {
            "base": base_sha,
            "days": a.days,
            "total_in_window": len(commits),
            "sampled": len(sampled),
            "seed": seed,
            "commits": sampled,
        }
        print(json.dumps(payload, indent=2), file=out)
    else:
        print(f"sample-commits: {len(sampled)} of {len(commits)} commits in last {a.days}d (seed={seed})",
              file=out)
        for c in sampled:
            print(f"- {c['sha'][:12]} [{c['reason']}] (+{c['insertions']}/-{c['deletions']}, "
                  f"{c['files_changed']}f) {c['subject']}", file=out)
    out.flush()
    return 0


def parser():
    p = argparse.ArgumentParser(description="Sample recent landed commits for post-merge quality audit.")
    p.add_argument("--repo-dir", required=True)
    p.add_argument("--base", default="HEAD")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--count", type=int, default=5)
    p.add_argument("--seed", type=int)
    p.add_argument("--json", action="store_true")
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        if a.days < 1 or a.count < 1:
            raise Refused("--days and --count must be >= 1")
        return cmd_sample(a, out)
    except Refused as exc:
        print(f"sample-commits: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"sample-commits: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"sample-commits: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
