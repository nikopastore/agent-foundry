#!/usr/bin/env python3
"""metrics: report review approval rates, review rounds, and friction hotspots.

  metrics.py [--repo OWNER/NAME] [--days N] [--json]

Reads $FOUNDRY_OVERLAY/reviews/reviews.jsonl and optional $FOUNDRY_OVERLAY/state/friction.jsonl.
Exit 0 done. Exit 1 REFUSED. Exit 2 BLOCKED.
"""
import argparse
import collections
import datetime
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import claim  # noqa: E402
import friction  # noqa: E402
import review_log as rl  # noqa: E402
from claim import Blocked, Refused  # noqa: E402


def compute_metrics(a):
    overlay = os.environ.get("FOUNDRY_OVERLAY")
    if not overlay:
        raise Blocked("FOUNDRY_OVERLAY is not set")
    rev_path = pathlib.Path(overlay) / "reviews" / "reviews.jsonl"
    rows, bad = rl.read_minimal(rev_path)
    if bad:
        raise Blocked("unreadable review log lines: " + "; ".join(bad[:5]))
    if a.repo:
        want = claim.norm_repo(a.repo)
        rows = [r for r in rows if r["_repo"] == want]
    if a.days is not None:
        if a.days < 1:
            raise Refused("--days must be >= 1")
        cutoff = claim.now() - datetime.timedelta(days=a.days)
        rows = [r for r in rows if r["_at"] >= cutoff]

    outcomes = collections.Counter(r["outcome"] for r in rows)
    lenses = collections.Counter(
        l for r in rows
        for l in (r.get("lenses") if isinstance(r.get("lenses"), list) else [])
        if isinstance(l, str)
    )
    mistakes = collections.Counter(
        m for r in rows
        for m in (r.get("mistakes") if isinstance(r.get("mistakes"), list) else [])
        if isinstance(m, str)
    )
    findings_total = {"blocker": 0, "major": 0, "minor": 0}
    for r in rows:
        f = r.get("findings")
        if isinstance(f, dict):
            for k in findings_total:
                val = f.get(k)
                if isinstance(val, int) and not isinstance(val, bool):
                    findings_total[k] += val

    r1 = [r for r in rows if r.get("round") == 1]
    r1_pass = sum(1 for r in r1 if r["outcome"] == "approve")
    first_pass_rate = round(r1_pass / len(r1), 4) if r1 else None

    max_rounds_by_tier = collections.defaultdict(dict)
    for r in rows:
        tier = r.get("tier") if isinstance(r.get("tier"), str) and r.get("tier") else "unknown"
        key = (r["_repo"], r.get("branch") or r["_sha"])
        rnd = r.get("round")
        val = rnd if isinstance(rnd, int) and not isinstance(rnd, bool) else 1
        max_rounds_by_tier[tier][key] = max(max_rounds_by_tier[tier].get(key, 0), val)
    mean_rounds = {t: round(sum(v.values()) / len(v), 2)
                   for t, v in sorted(max_rounds_by_tier.items()) if v}

    fr_path = pathlib.Path(overlay) / "state" / "friction.jsonl"
    fr_rows = friction.read_all(fr_path) if fr_path.exists() else []
    if a.repo:
        want = claim.norm_repo(a.repo)
        fr_rows = [r for r in fr_rows if r["_repo"] == want]
    hotspots = [{"repo": r, "path": p, "category": c, "count": n}
                for (r, p, c), n in collections.Counter(
                    (r["_repo"], r["path"], r["category"]) for r in fr_rows).most_common(10)]

    return {
        "reviews_total": len(rows),
        "first_pass_approval_rate": first_pass_rate,
        "round1_count": len(r1),
        "mean_rounds_by_tier": mean_rounds,
        "outcomes": dict(outcomes),
        "findings": findings_total,
        "top_lenses": [{"lens": k, "count": v} for k, v in lenses.most_common(10)],
        "top_mistakes": [{"code": k, "count": v} for k, v in mistakes.most_common(10)],
        "friction_total": len(fr_rows),
        "friction_hotspots": hotspots,
    }


def main(argv=None, out=None):
    out = out or sys.stdout
    p = argparse.ArgumentParser(description="Factory review and friction metrics.")
    p.add_argument("--repo")
    p.add_argument("--days", type=int)
    p.add_argument("--json", action="store_true")
    try:
        a = p.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        m = compute_metrics(a)
        if a.json:
            print(json.dumps(m, indent=2), file=out)
        else:
            rate = f"{m['first_pass_approval_rate'] * 100:.1f}%" if m["first_pass_approval_rate"] is not None else "n/a"
            print(f"metrics: {m['reviews_total']} reviews · round-1 approve: {rate} ({m['round1_count']} r1)",
                  file=out)
            if m["mean_rounds_by_tier"]:
                print("mean rounds: " + ", ".join(f"{k}={v}" for k, v in m["mean_rounds_by_tier"].items()),
                      file=out)
            if m["outcomes"]:
                print("outcomes: " + ", ".join(f"{k}={v}" for k, v in sorted(m["outcomes"].items())),
                      file=out)
            if m["top_mistakes"]:
                print("top mistakes: " + ", ".join(f"{x['code']}={x['count']}" for x in m["top_mistakes"][:5]),
                      file=out)
            print(f"friction: {m['friction_total']} items", file=out)
            for h in m["friction_hotspots"][:5]:
                print(f"- {h['count']}x [{h['category']}] {h['repo']} {h['path']}", file=out)
        out.flush()
        return 0
    except Refused as exc:
        print(f"metrics: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"metrics: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"metrics: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
