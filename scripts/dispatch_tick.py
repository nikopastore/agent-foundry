#!/usr/bin/env python3
"""dispatch-tick: read-only multi-ticket coordinator planner.

  dispatch_tick.py --repo OWNER/NAME [--repo OWNER/NAME ...]
                   [--max-open-prs 3] [--max-workers 3]
                   [--max-ci-rounds 2] [--max-review-rounds 2]
                   [--stale-minutes 30] [--merged-days 3]
                   [--claim-warn-hours 2] [--exclude-author USER ...]
                   [--ready-label LABEL] [--json]

Reads $FOUNDRY_OVERLAY (claims, heartbeats, reviews) and GitHub PRs/issues via `gh`,
then emits bounded cleanup, heal-PR, external-review, start-ticket, and escalate plans.
Exit 0 complete. Exit 1 REFUSED (bad args). Exit 2 BLOCKED (any source unreadable).
"""
import argparse
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import route
import claim  # noqa: E402
import foundry_status as fs  # noqa: E402
import secrets_guard as sg  # noqa: E402
from claim import Blocked, Refused  # noqa: E402

FAIL_CONCLUSIONS = {"FAILURE", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED", "CANCELLED"}
FAIL_STATES = {"FAILURE", "ERROR"}
BLOCKED_ISSUE_LABELS = {"blocked", "waiting-owner", "on-hold", "needs-decision", "duplicate", "wontfix"}
T3_LABELS = {"t3", "tier:t3", "one-way", "one-way-door"}
ISSUE_REF_RE = re.compile(r"(?:^|[^a-z0-9])(?:#|(?:gh|issue|pr|t)[-_]?)(\d+)\b", re.I)


def gh_json(args, label, blocked):
    try:
        done = subprocess.run(
            ["gh", *args],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=120, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        blocked.append(f"{label}: {exc}")
        return None
    if done.returncode != 0:
        err = done.stderr.decode(errors="replace").strip()[-300:]
        blocked.append(f"{label}: gh failed: {err}")
        return None
    try:
        data = json.loads(done.stdout)
        if not isinstance(data, list):
            raise TypeError("not a JSON list")
        return data
    except (ValueError, TypeError) as exc:
        blocked.append(f"{label}: bad JSON: {exc}")
        return None


def _label_names(obj):
    out = []
    for lb in obj.get("labels") or []:
        if isinstance(lb, dict) and lb.get("name"):
            out.append(str(lb["name"]).strip())
        elif isinstance(lb, str) and lb.strip():
            out.append(lb.strip())
    return out


def _has_failing_ci(pr):
    for chk in pr.get("statusCheckRollup") or []:
        if not isinstance(chk, dict):
            continue
        concl = str(chk.get("conclusion") or "").upper()
        state = str(chk.get("state") or "").upper()
        if concl in FAIL_CONCLUSIONS or state in FAIL_STATES:
            return True
    return False


def _issue_nums(text):
    nums = set()
    if not text:
        return nums
    for m in ISSUE_REF_RE.finditer(text):
        nums.add(int(m.group(1)))
    return nums


def _issue_priority(labels_low):
    if {"p0", "urgent", "critical"} & labels_low:
        return 0
    if {"p1", "high", "bug"} & labels_low:
        return 1
    return 2


def plan_tick(a, now=None):
    now = now or claim.now()
    blocked = []
    repos = []
    for r in a.repo:
        nr = claim.norm_repo(r)
        if nr not in repos:
            repos.append(nr)

    overlay = os.environ.get("FOUNDRY_OVERLAY")
    if not overlay:
        blocked.append("FOUNDRY_OVERLAY is not set")
        return {
            "generated_at": now.isoformat(),
            "repos": repos,
            "capacity": {"max_open_prs": a.max_open_prs, "max_workers": a.max_workers,
                         "active_workers": 0, "global_worker_slots": 0, "by_repo": {}},
            "actions": {"cleanup": [], "heal_pr": [], "external_pr_review": [],
                        "start_ticket": [], "needs_owner_spec": [], "escalate": []},
            "paused_reasons": ["FOUNDRY_OVERLAY is not set"],
            "blocked_sources": blocked,
        }

    root = pathlib.Path(overlay)
    claims_ok = True
    try:
        folder = claim.claims_dir()
        with claim.Lock(folder):
            claims = claim.load_all(folder)
    except (Blocked, OSError) as exc:
        blocked.append(f"claims: {exc}")
        claims = []
        claims_ok = False

    heartbeats = fs.read_heartbeats(root / "state" / "heartbeats", blocked)
    reviews = fs.read_reviews(root / "reviews" / "reviews.jsonl", blocked)

    cutoff = now - datetime.timedelta(days=a.merged_days)
    cutoff_date = cutoff.date().isoformat()
    open_prs_by_repo = {}
    merged_prs_by_repo = {}
    issues_by_repo = {}
    for repo in repos:
        open_prs_by_repo[repo] = gh_json(
            ["pr", "list", "--repo", repo, "--state", "open", "--limit", "100", "--json",
             "number,title,state,headRefName,headRefOid,author,url,isDraft,mergeStateStatus,"
             "reviewDecision,statusCheckRollup,updatedAt,labels"],
            f"open PRs {repo}", blocked,
        )
        merged_prs_by_repo[repo] = gh_json(
            ["pr", "list", "--repo", repo, "--state", "merged", "--limit", "100",
             "--search", f"merged:>={cutoff_date}", "--json",
             "number,title,state,headRefName,headRefOid,author,url,mergedAt,updatedAt"],
            f"merged PRs {repo}", blocked,
        )
        issues_by_repo[repo] = gh_json(
            ["issue", "list", "--repo", repo, "--state", "open", "--limit", "100",
             "--json", "number,title,url,labels,assignees,updatedAt"],
            f"open issues {repo}", blocked,
        )

    merged_by_branch = {}
    for repo, prs in merged_prs_by_repo.items():
        if prs is None:
            continue
        for pr in prs:
            br = pr.get("headRefName")
            if br:
                merged_by_branch[(repo, br)] = pr

    cleanup = []
    cleaned_keys = set()
    repo_set = set(repos)
    for c in claims:
        if c["repo"] not in repo_set:
            continue
        key = (c["repo"], c["ticket"], c["holder"])
        mpr = merged_by_branch.get((c["repo"], c.get("branch"))) if c.get("branch") else None
        cmd = f"python3 scripts/claim.py release --repo {c['repo']} --ticket {c['ticket']} --holder {c['holder']}"
        if mpr:
            cleanup.append({
                "repo": c["repo"], "ticket": c["ticket"], "holder": c["holder"],
                "branch": c.get("branch"), "pr_number": mpr.get("number"),
                "reason": "pr-merged", "command": cmd,
            })
            cleaned_keys.add(key)
        elif c["_expires"] <= now:
            cleanup.append({
                "repo": c["repo"], "ticket": c["ticket"], "holder": c["holder"],
                "branch": c.get("branch"), "pr_number": None,
                "reason": "claim-expired", "command": cmd,
            })
            cleaned_keys.add(key)

    live_claims = [c for c in claims if c["repo"] in repo_set and (c["repo"], c["ticket"], c["holder"]) not in cleaned_keys]
    exclude_authors = {u.strip().lower() for u in a.exclude_author if u.strip()}

    heal_pr = []
    external_pr_review = []
    escalate = []
    has_dirty_owned = {repo: False for repo in repos}

    for repo in repos:
        prs = open_prs_by_repo[repo]
        if prs is None:
            continue
        for pr in prs:
            if pr.get("isDraft"):
                continue
            pr_num = pr.get("number")
            branch = pr.get("headRefName") or ""
            head_sha = pr.get("headRefOid") or ""
            author = str((pr.get("author") or {}).get("login") or "").strip()
            title = sg.redact(str(pr.get("title") or ""))
            url = str(pr.get("url") or "")
            labels = _label_names(pr)
            labels_low = {l.lower() for l in labels}
            rev = reviews.get((repo, branch))

            if author.lower() in exclude_authors:
                reviewed_head = bool(rev and rev.get("sha") == head_sha)
                if not reviewed_head:
                    external_pr_review.append({
                        "repo": repo, "pr_number": pr_num, "branch": branch,
                        "head_sha": head_sha, "author": author, "title": title, "url": url,
                        "note": "external author: read-only /external-pr-intake only; never edit branch",
                    })
                continue

            reasons = []
            if pr.get("mergeStateStatus") == "DIRTY":
                reasons.append("dirty")
                has_dirty_owned[repo] = True
            if _has_failing_ci(pr):
                reasons.append("failing-ci")
            if pr.get("reviewDecision") == "CHANGES_REQUESTED" or (rev and rev.get("outcome") == "changes"):
                reasons.append("changes-requested")

            rev_round = rev.get("round") if rev and isinstance(rev.get("round"), int) else 0
            tier = (rev.get("tier") if rev else None) or ("T3" if {"t3", "tier:t3"} & labels_low else None)
            is_one_way = bool({"one-way", "one-way-door"} & labels_low)

            if reasons:
                if "changes-requested" in reasons and rev_round >= a.max_review_rounds:
                    escalate.append({
                        "repo": repo, "reason": "review-round-cap", "pr_number": pr_num,
                        "branch": branch, "head_sha": head_sha,
                        "detail": f"changes requested at review round {rev_round} (cap {a.max_review_rounds})",
                    })
                else:
                    prio = 1 if "dirty" in reasons else (2 if "failing-ci" in reasons else 3)
                    heal_pr.append({
                        "repo": repo, "pr_number": pr_num, "branch": branch, "head_sha": head_sha,
                        "title": title, "url": url, "reasons": reasons,
                        "review_round": rev_round, "priority": prio,
                        "routing": route.hint(tier, is_one_way or bool(T3_LABELS & labels_low), repair=True),
                    })
            elif (tier == "T3" or is_one_way) and (
                (rev and rev.get("outcome") == "approve") or pr.get("reviewDecision") == "APPROVED"
            ):
                escalate.append({
                    "repo": repo, "reason": "waiting-owner-approval", "pr_number": pr_num,
                    "branch": branch, "head_sha": head_sha,
                    "detail": "T3/one-way PR ready for owner merge approval",
                })

    heal_pr.sort(key=lambda item: (item["priority"], item["repo"], item["pr_number"]))

    stale_after = a.stale_minutes * 60
    warn_delta = datetime.timedelta(hours=a.claim_warn_hours)
    live_hb_tickets = set()
    for sid, hb in sorted(heartbeats.items()):
        age_s = (now - hb["at"]).total_seconds()
        is_fresh = age_s <= stale_after
        if is_fresh and hb["state"] in ("working", "waiting-ci") and hb["ticket"]:
            live_hb_tickets.add(hb["ticket"])
        if hb["state"] in ("waiting-owner", "at-prompt"):
            escalate.append({
                "repo": None, "reason": "waiting-owner", "session": sid,
                "ticket": hb["ticket"], "detail": sg.redact(hb["action"]),
            })
        if "BLOCKED" in hb["action"]:
            escalate.append({
                "repo": None, "reason": "blocked", "session": sid,
                "ticket": hb["ticket"], "detail": sg.redact(hb["action"]),
            })

    for (repo, branch), rev in sorted(reviews.items()):
        if repo in repo_set and rev.get("outcome") == "blocked":
            escalate.append({
                "repo": repo, "reason": "blocked", "branch": branch,
                "head_sha": rev.get("sha"), "detail": "latest review outcome is blocked",
            })

    for c in live_claims:
        matching_fresh = [
            hb for hb in heartbeats.values()
            if hb["ticket"] == c["ticket"] and (now - hb["at"]).total_seconds() <= stale_after
        ]
        if not matching_fresh:
            escalate.append({
                "repo": c["repo"], "reason": "stale", "ticket": c["ticket"],
                "holder": c["holder"], "branch": c.get("branch"),
                "detail": f"no heartbeat in last {a.stale_minutes:g}m",
            })
        if c["_expires"] - now <= warn_delta:
            escalate.append({
                "repo": c["repo"], "reason": "claim-expiring", "ticket": c["ticket"],
                "holder": c["holder"], "branch": c.get("branch"),
                "detail": f"claim expires at {c['expires_at']}",
            })

    active_claim_tickets = {(c["repo"], c["ticket"]) for c in live_claims}
    known_tickets = {c["ticket"] for c in live_claims}
    extra_hb_workers = len([t for t in live_hb_tickets if t not in known_tickets])
    active_workers = len(active_claim_tickets) + extra_hb_workers
    global_worker_slots = max(0, a.max_workers - active_workers)

    start_ticket = []
    needs_owner_spec = []
    paused_reasons = []
    by_repo_cap = {}

    for repo in repos:
        open_prs = open_prs_by_repo[repo]
        issues = issues_by_repo[repo]
        open_pr_count = len(open_prs) if open_prs is not None else None
        repo_slots = max(0, a.max_open_prs - open_pr_count) if open_pr_count is not None else 0
        by_repo_cap[repo] = {"open_prs": open_pr_count, "max_open_prs": a.max_open_prs, "slots": repo_slots}

        if not claims_ok or open_prs is None or issues is None:
            paused_reasons.append(f"{repo}: blocked source prevents starting new tickets")
            continue
        if has_dirty_owned[repo]:
            paused_reasons.append(f"{repo}: rebase DIRTY PR(s) before opening new branches")
            continue
        if repo_slots <= 0 or global_worker_slots <= 0:
            continue

        active_nums = set()
        for c in live_claims:
            if c["repo"] == repo:
                active_nums |= _issue_nums(c["ticket"])
                active_nums |= _issue_nums(c.get("branch"))
        for t in live_hb_tickets:
            active_nums |= _issue_nums(t)
        for pr in open_prs:
            active_nums |= _issue_nums(pr.get("headRefName"))
            active_nums |= _issue_nums(pr.get("title"))

        ready_want = a.ready_label.strip().lower() if a.ready_label else None
        candidates = []
        for iss in issues:
            num = iss.get("number")
            if not isinstance(num, int) or num in active_nums:
                continue
            labels = _label_names(iss)
            labels_low = {l.lower() for l in labels}
            if BLOCKED_ISSUE_LABELS & labels_low:
                continue
            if ready_want and ready_want not in labels_low:
                continue
            title = sg.redact(str(iss.get("title") or ""))
            url = str(iss.get("url") or "")
            if T3_LABELS & labels_low:
                needs_owner_spec.append({
                    "repo": repo, "issue_number": num, "title": title, "url": url,
                    "labels": labels, "reason": "requires owner spec approval before build",
                })
                continue
            tier_hint = "T2" if ({"t2", "tier:t2"} & labels_low) else "T1"
            candidates.append((_issue_priority(labels_low), num, {
                "repo": repo, "issue_number": num, "title": title, "url": url,
                "labels": labels, "tier_hint": tier_hint, "routing": route.hint(tier_hint),
            }))

        candidates.sort(key=lambda item: (item[0], item[1]))
        take = min(repo_slots, global_worker_slots)
        for _, _, entry in candidates[:take]:
            start_ticket.append(entry)
            global_worker_slots -= 1

    return {
        "generated_at": now.isoformat(),
        "repos": repos,
        "capacity": {
            "max_open_prs": a.max_open_prs,
            "max_workers": a.max_workers,
            "active_workers": active_workers,
            "global_worker_slots": max(0, a.max_workers - active_workers),
            "by_repo": by_repo_cap,
        },
        "actions": {
            "cleanup": cleanup,
            "heal_pr": heal_pr,
            "external_pr_review": external_pr_review,
            "start_ticket": start_ticket,
            "needs_owner_spec": needs_owner_spec,
            "escalate": escalate,
        },
        "paused_reasons": paused_reasons,
        "blocked_sources": blocked,
    }


def format_text(plan):
    cap = plan["capacity"]
    lines = [
        f"CAPACITY: workers={cap['active_workers']}/{cap['max_workers']} "
        f"(slots={cap['global_worker_slots']})",
    ]
    for repo, rc in cap["by_repo"].items():
        op = rc["open_prs"] if rc["open_prs"] is not None else "?"
        lines.append(f"  {repo}: open_prs={op}/{rc['max_open_prs']} (slots={rc['slots']})")

    sections = (
        ("CLEANUP", plan["actions"]["cleanup"],
         lambda x: f"{x['repo']} {x['ticket']} [{x['reason']}] -> {x['command']}"),
        ("HEAL PR", plan["actions"]["heal_pr"],
         lambda x: f"{x['repo']}#{x['pr_number']} ({x['branch']}) [{','.join(x['reasons'])}] {x['title']}"),
        ("EXTERNAL PR REVIEW", plan["actions"]["external_pr_review"],
         lambda x: f"{x['repo']}#{x['pr_number']} by {x['author']} ({x['branch']}) -> /external-pr-intake"),
        ("START TICKET", plan["actions"]["start_ticket"],
         lambda x: f"{x['repo']}#{x['issue_number']} [{x['tier_hint']}] {x['title']}"),
        ("NEEDS OWNER SPEC", plan["actions"]["needs_owner_spec"],
         lambda x: f"{x['repo']}#{x['issue_number']} {x['title']} ({x['reason']})"),
        ("ESCALATE", plan["actions"]["escalate"],
         lambda x: f"[{x['reason']}] {x.get('repo') or '-'} {x.get('ticket') or x.get('branch') or x.get('session') or ''}: {x['detail']}"),
    )
    for title, items, fmt in sections:
        if items:
            lines.append(f"{title} ({len(items)}):")
            for item in items:
                lines.append(f"- {fmt(item)}")
    if plan["paused_reasons"]:
        lines.append("PAUSED:")
        for p in plan["paused_reasons"]:
            lines.append(f"- {p}")
    if plan["blocked_sources"]:
        lines.append("BLOCKED SOURCES:")
        for b in plan["blocked_sources"]:
            lines.append(f"- {b}")
    return "\n".join(lines)


def parser():
    p = argparse.ArgumentParser(description="Read-only multi-ticket coordinator planner.")
    p.add_argument("--repo", action="append", required=True, help="owner/name to dispatch")
    p.add_argument("--max-open-prs", type=int, default=3)
    p.add_argument("--max-workers", type=int, default=3)
    p.add_argument("--max-ci-rounds", type=int, default=2)
    p.add_argument("--max-review-rounds", type=int, default=2)
    p.add_argument("--stale-minutes", type=float, default=30)
    p.add_argument("--merged-days", type=float, default=3)
    p.add_argument("--claim-warn-hours", type=float, default=2)
    p.add_argument("--exclude-author", action="append", default=[])
    p.add_argument("--ready-label")
    p.add_argument("--json", action="store_true")
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        if a.max_open_prs < 1 or a.max_workers < 1 or a.max_ci_rounds < 1 or a.max_review_rounds < 1:
            raise Refused("--max-open-prs, --max-workers, --max-ci-rounds, --max-review-rounds must be >= 1")
        if not (0 < a.stale_minutes <= 10080 and 0 < a.merged_days <= 365 and 0 < a.claim_warn_hours <= 168):
            raise Refused("time windows out of allowed bounds")
        plan = plan_tick(a)
        if a.json:
            print(json.dumps(plan, indent=2), file=out)
        else:
            print(format_text(plan), file=out)
        out.flush()
        return 2 if plan["blocked_sources"] else 0
    except Refused as exc:
        print(f"dispatch-tick: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"dispatch-tick: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"dispatch-tick: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
