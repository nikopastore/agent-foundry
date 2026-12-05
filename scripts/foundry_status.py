#!/usr/bin/env python3
"""foundry-status: one JSON view of every work item and the stage it is at.

  foundry_status.py [--repo OWNER/NAME ...] [--stale-minutes N] [--merged-days N]
                    [--claim-warn-hours N] [--pool-size N]

Sources, all under $FOUNDRY_OVERLAY unless noted:
  claims       state/claims/          (scripts/claim.py)
  heartbeats   state/heartbeats/*     one file per session; the last line is current
                                      (schemas/heartbeat.md)
  reviews      reviews/reviews.jsonl  one line per review (schemas/review-log.md)
  pull requests  GitHub, through `gh`, for every repo named by --repo or by a claim

Stages, first match wins:
  merged           its pull request merged in the last --merged-days days
  pr-open          an open pull request
  waiting-owner    the session's heartbeat is waiting-owner or at-prompt
  ready-to-push    the latest review of the branch approved it
  in-review        heartbeat waiting-review, or the latest review asked for changes
  building         heartbeat working or waiting-ci
  claimed          a live claim and nothing newer
  intake           a ticket seen in a heartbeat with no claim
Flags: blocked (a review outcome or heartbeat says BLOCKED), stale (a live claim whose
session has no heartbeat inside --stale-minutes), claim-expiring (the item is not merged
and its live claim ends within --claim-warn-hours).

"pooled" lists each of the stages in-review, waiting-owner, ready-to-push and pr-open that
holds at least --pool-size items, with the count and the age in seconds of its oldest item
(oldest_age_s, null when no item has a time for that stage: the pull request's last update,
the waiting heartbeat, or the latest review).

Output: JSON on stdout. Exit 0 when every source was read. Exit 2 when any source could
not be read: the JSON is still printed, with each failure in "blocked_sources". A board
must show those, never treat the view as complete.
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
import claim  # noqa: E402

STAGES = ["intake", "claimed", "building", "in-review", "ready-to-push", "waiting-owner",
          "pr-open", "merged"]
HB_STATES = {"working", "waiting-ci", "waiting-review", "waiting-owner", "at-prompt", "idle", "done"}
OUTCOMES = {"approve", "changes", "blocked", "owner-accepted"}
WAITING = ("waiting-owner", "at-prompt")
OPEN_LIMIT = 1000
MERGED_LIMIT = 200
# Which heartbeat state speaks for a ticket when several sessions work on it.
URGENCY = {"waiting-owner": 6, "at-prompt": 6, "waiting-review": 5, "working": 4, "waiting-ci": 4,
           "idle": 2, "done": 1}
HB_LINE = re.compile(r"^(\S+) (\S+) (\S+) (\S+)(?: (.*))?$")
POOL_STAGES = ["in-review", "waiting-owner", "ready-to-push", "pr-open"]


def parse_time(text):
    text = text.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        text += "T00:00:00+00:00"  # A date alone counts as the start of that day, UTC.
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    moment = datetime.datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError(f"time has no zone: {text}")
    return moment.astimezone(datetime.timezone.utc)


def read_heartbeats(folder, blocked):
    """Return {session: {at, role, ticket, state, action}} from the last line of each file."""
    out = {}
    if not folder.is_dir():
        blocked.append(f"heartbeats: folder missing: {folder}")
        return out
    for path in sorted(folder.iterdir()):
        if path.name.startswith(".") or not path.is_file():
            continue
        try:
            lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
            if not lines:
                continue
            if path.stem in out:
                raise ValueError(f"a second file for session {path.stem}")
            m = HB_LINE.match(lines[-1])
            if not m or m.group(4) not in HB_STATES:
                raise ValueError(f"last line is not a heartbeat: {lines[-1][:120]!r}")
            out[path.stem] = {"at": parse_time(m.group(1)), "role": m.group(2),
                              "ticket": None if m.group(3) == "-" else m.group(3),
                              "state": m.group(4), "action": m.group(5) or ""}
        except (OSError, ValueError) as exc:
            blocked.append(f"heartbeats: {path.name}: {exc}")
    return out


def read_reviews(path, blocked):
    """Return {(repo, branch): latest review line} by time."""
    out = {}
    if not path.exists():
        blocked.append(f"reviews: file missing: {path}")
        return out
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        blocked.append(f"reviews: {exc}")
        return out
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
            if not isinstance(r, dict):
                raise TypeError("not an object")
            key = (claim.norm_repo(str(r["repo"])), str(r["branch"]))
            r["_at"] = parse_time(str(r["at"]))
            if r.get("outcome") not in OUTCOMES:
                raise ValueError(f"outcome {r.get('outcome')!r} is not one of {sorted(OUTCOMES)}")
        except (ValueError, KeyError, TypeError, AttributeError, claim.Refused) as exc:
            blocked.append(f"reviews: line {n}: {exc}")
            continue
        if key not in out or r["_at"] >= out[key]["_at"]:
            out[key] = r
    return out


def gh_list(repo, state, limit, blocked, search=None):
    try:
        done = subprocess.run(
            ["gh", "pr", "list", "--repo", repo, "--state", state, "--limit", str(limit),
             *(["--search", search] if search else []),
             "--json", "number,title,state,headRefName,author,url,mergedAt,isDraft,updatedAt"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        blocked.append(f"pull requests {repo} {state}: {exc}")
        return None
    if done.returncode != 0:
        blocked.append(f"pull requests {repo} {state}: gh failed: "
                       + done.stderr.decode(errors="replace").strip()[-300:])
        return None
    try:
        prs = json.loads(done.stdout)
        if not isinstance(prs, list):
            raise TypeError("not a list")
        return prs
    except (ValueError, TypeError) as exc:
        blocked.append(f"pull requests {repo} {state}: bad output: {exc}")
        return None


def read_prs(repo, cutoff, blocked):
    """Every open PR, and the PRs merged since cutoff. A list cut by its limit is BLOCKED."""
    prs = []
    opened = gh_list(repo, "open", OPEN_LIMIT, blocked)
    if opened is not None:
        if len(opened) >= OPEN_LIMIT:
            blocked.append(f"pull requests {repo}: {len(opened)} open, the most this reads; some were not seen")
        prs += opened
    # gh sorts by creation date, so ask GitHub for the merge window itself.
    merged = gh_list(repo, "merged", MERGED_LIMIT, blocked, search=f"merged:>={cutoff.date().isoformat()}")
    if merged is not None:
        if len(merged) >= MERGED_LIMIT:
            blocked.append(f"pull requests {repo}: {len(merged)} merged since the cutoff, the most this reads")
        prs += merged
    return prs


def since_of(item, hb, pr_updated):
    """When the item reached its stage, as far as the data shows, else None."""
    stage, review = item["stage"], item.get("review") or {}
    try:
        if stage == "pr-open":
            return parse_time(str(pr_updated)) if pr_updated else None
        if stage in ("ready-to-push", "in-review") and review.get("at"):
            return parse_time(review["at"])
    except (ValueError, OverflowError):  # A time that cannot be read leaves the age null, nothing else.
        return None
    if stage in ("waiting-owner", "in-review") and hb:
        return hb["at"]
    return None


def stage_of(item, now, merged_days):
    pr, hb, review = item.get("pr"), item.get("heartbeat"), item.get("review")
    if pr and pr["state"] == "MERGED":
        return "merged"
    if pr and pr["state"] == "OPEN":
        return "pr-open"
    if hb and hb["state"] in ("waiting-owner", "at-prompt"):
        return "waiting-owner"
    # The card shows the reviewed SHA: an approval holds for that commit only.
    if review and review.get("outcome") in ("approve", "owner-accepted"):
        return "ready-to-push"
    if (hb and hb["state"] == "waiting-review") or (review and review.get("outcome") in ("changes", "blocked")):
        return "in-review"
    if hb and hb["state"] in ("working", "waiting-ci"):
        return "building"
    if item.get("claim"):
        return "claimed"
    return "intake"


def build(args, now):
    blocked = []
    overlay = os.environ.get("FOUNDRY_OVERLAY")
    if not overlay:
        return {"generated_at": now.isoformat(), "items": [], "sessions": [], "pooled": [],
                "blocked_sources": ["FOUNDRY_OVERLAY is not set"]}
    root = pathlib.Path(overlay)
    try:
        folder = claim.claims_dir()
        with claim.Lock(folder):
            claims = claim.load_all(folder)
    except (claim.Blocked, OSError) as exc:
        blocked.append(f"claims: {exc}")
        claims = []
    heartbeats = read_heartbeats(root / "state" / "heartbeats", blocked)
    reviews = read_reviews(root / "reviews" / "reviews.jsonl", blocked)

    items = {}
    for c in claims:
        if c["_expires"] <= now:
            continue
        key = (c["repo"], c["branch"] or f"ticket:{c['ticket']}")
        items[key] = {"repo": c["repo"], "branch": c["branch"] or None, "ticket": c["ticket"],
                      "holder": c["holder"], "paths": c["paths"],
                      "claim": {"expires_at": c["expires_at"]}, "_expires": c["_expires"]}
        if not c["branch"]:
            items[key]["no_branch"] = True  # Reviews and PRs join by branch: none can join this.

    repos = sorted({claim.norm_repo(r) for r in args.repo} | {c["repo"] for c in claims})
    cutoff = now - datetime.timedelta(days=args.merged_days)
    for repo in repos:
        for pr in read_prs(repo, cutoff, blocked):
            try:
                if pr["state"] not in ("OPEN", "MERGED"):
                    continue
                if pr["state"] == "MERGED" and (not pr.get("mergedAt") or parse_time(pr["mergedAt"]) < cutoff):
                    continue
                key = (repo, pr["headRefName"])
                item = items.setdefault(key, {"repo": repo, "branch": pr["headRefName"],
                                              "ticket": None, "holder": None})
                # Branch names get reused: an open PR beats a merged one, then the newer number.
                rank = (pr["state"] == "OPEN", int(pr["number"]))
                old = item.get("pr")
                if old and (old["state"] == "OPEN", old["number"]) >= rank:
                    continue
                item["pr"] = {"number": pr["number"], "state": pr["state"], "title": pr.get("title", ""),
                              "url": pr.get("url", ""), "draft": bool(pr.get("isDraft")),
                              "author": (pr.get("author") or {}).get("login")}
                item["_pr_updated"] = pr.get("updatedAt")
                if not item["holder"]:
                    item["holder"] = item["pr"]["author"]
            except (KeyError, TypeError, ValueError) as exc:
                blocked.append(f"pull requests {repo}: entry {exc}")

    blocked_cutoff = now - datetime.timedelta(days=args.blocked_days)
    for (repo, branch), r in reviews.items():
        item = items.get((repo, branch))
        if item is None:
            # Work that stopped while BLOCKED keeps a card: its claim may have run out.
            if r.get("outcome") != "blocked" or r["_at"] < blocked_cutoff:
                continue
            item = items.setdefault((repo, branch), {"repo": repo, "branch": branch, "ticket": None,
                                                     "holder": None})
        item["review"] = {"sha": r.get("sha", ""), "outcome": r.get("outcome"), "round": r.get("round"),
                          "at": r["_at"].isoformat(), "findings": r.get("findings")}

    sessions = []
    by_ticket = {}
    stale_after = args.stale_minutes * 60
    for sid, hb in heartbeats.items():
        age = (now - hb["at"]).total_seconds()
        sessions.append({"session": sid, "role": hb["role"], "ticket": hb["ticket"], "state": hb["state"],
                         "action": hb["action"], "at": hb["at"].isoformat(), "age_s": int(age)})
        if hb["ticket"]:
            by_ticket.setdefault(hb["ticket"], []).append((sid, hb))
        elif hb["state"] in WAITING:
            # A session waiting on the owner with no ticket still needs them: give it a card.
            by_ticket.setdefault(f"session:{sid}", []).append((sid, hb))

    def live(b):
        # A session that last said it waits on the owner keeps waiting until it writes again:
        # that line never ages out. Other states count only while fresh.
        return b[1]["state"] in WAITING or (now - b[1]["at"]).total_seconds() <= stale_after

    def speaker(beats):
        """The heartbeat that speaks for a ticket: the most urgent live one, else the newest."""
        fresh = [b for b in beats if live(b)]
        pool = fresh or beats
        return max(pool, key=lambda b: (URGENCY.get(b[1]["state"], 0) if fresh else 0, b[1]["at"]))

    for ticket, beats in by_ticket.items():
        sid, hb = speaker(beats)
        match = [i for i in items.values() if i.get("ticket") == ticket]
        if not match:
            match = [items.setdefault(("?", f"ticket:{ticket}"),
                                      {"repo": None, "branch": None,
                                       "ticket": None if ticket.startswith("session:") else ticket,
                                       "holder": sid})]
        # Each file's last line is that session's current word: a BLOCKED there stands until
        # the same session writes again, whatever other sessions on the ticket say.
        any_blocked = any("BLOCKED" in b[1]["action"] for b in beats)
        any_waiting = any(b[1]["state"] in WAITING for b in beats)
        for item in match:
            item["heartbeat"] = {"session": sid, "state": hb["state"], "action": hb["action"],
                                 "at": hb["at"].isoformat(), "age_s": int((now - hb["at"]).total_seconds()),
                                 "sessions": len(beats), "_raw": hb, "_blocked": any_blocked,
                                 "_waiting": any_waiting}

    out_items, since = [], []
    warn = datetime.timedelta(hours=args.claim_warn_hours)
    for item in items.values():
        hb = item.get("heartbeat")
        raw = hb.pop("_raw") if hb else None
        hb_blocked = hb.pop("_blocked") if hb else False
        hb_waiting = hb.pop("_waiting") if hb else False
        item["stage"] = stage_of({**item, "heartbeat": raw}, now, args.merged_days)
        flags = []
        review = item.get("review") or {}
        if review.get("outcome") == "blocked" or hb_blocked:
            flags.append("blocked")
        if item.get("claim") and (not hb or hb["age_s"] > stale_after):
            flags.append("stale")
        if hb_waiting and item["stage"] != "waiting-owner":
            flags.append("waiting-owner")  # e.g. a PR open and waiting for the owner's merge yes.
        if item.pop("no_branch", False):
            flags.append("no-branch")
        expires = item.pop("_expires", None)
        if expires is not None and item["stage"] != "merged" and expires - now <= warn:
            flags.append("claim-expiring")
        item["flags"] = flags
        since.append(since_of(item, raw, item.pop("_pr_updated", None)))
        out_items.append(item)
    pooled = []
    for stage in POOL_STAGES:
        group = [t for i, t in zip(out_items, since) if i["stage"] == stage]
        if len(group) >= args.pool_size:
            ages = [int((now - t).total_seconds()) for t in group if t]
            pooled.append({"stage": stage, "count": len(group), "oldest_age_s": max(ages) if ages else None})
    out_items.sort(key=lambda i: (-STAGES.index(i["stage"]), i.get("repo") or "", i.get("branch") or ""))
    sessions.sort(key=lambda s: s["age_s"])
    return {"generated_at": now.isoformat(), "items": out_items, "sessions": sessions,
            "pooled": pooled, "blocked_sources": blocked}


def warn_hours(text):
    """--claim-warn-hours: hours in (0, 168]. The error never repeats the value."""
    try:
        value = float(text)
    except ValueError:
        value = None
    if value is None or not 0 < value <= 168:
        raise argparse.ArgumentTypeError("must be a number of hours in (0, 168]")
    return value


def pool_size(text):
    """--pool-size: a whole number from 1 to 1000. The error never repeats the value."""
    try:
        value = int(text)
    except ValueError:
        value = 0
    if not 1 <= value <= 1000:
        raise argparse.ArgumentTypeError("must be a whole number from 1 to 1000")
    return value


def main(argv=None, out=None):
    out = out or sys.stdout
    p = argparse.ArgumentParser(description="One JSON view of every work item and its stage.")
    p.add_argument("--repo", action="append", default=[], help="owner/name to read pull requests from")
    p.add_argument("--stale-minutes", type=float, default=30)
    p.add_argument("--merged-days", type=float, default=3)
    p.add_argument("--blocked-days", type=float, default=7,
                   help="how long a BLOCKED review keeps a card after its claim and PR are gone")
    p.add_argument("--claim-warn-hours", type=warn_hours, default=2,
                   help="flag claim-expiring when a claim ends within this many hours, in (0, 168]")
    p.add_argument("--pool-size", type=pool_size, default=3,
                   help="list a stage under pooled when it holds at least this many items, 1 to 1000")
    a = p.parse_args(argv)
    if not (0 < a.blocked_days <= 365 and 0 < a.merged_days <= 365 and 0 < a.stale_minutes <= 10080):
        p.error("--blocked-days and --merged-days must be in (0, 365], --stale-minutes in (0, 10080]")
    now = claim.now()
    try:
        view = build(a, now)
    except (Exception, KeyboardInterrupt) as exc:  # Unexpected: BLOCKED, never a traceback.
        view = {"generated_at": now.isoformat(), "items": [], "sessions": [], "pooled": [],
                "blocked_sources": [f"unexpected {type(exc).__name__}: {exc}"]}
    try:
        json.dump(view, out, indent=1, sort_keys=True)
        out.write("\n")
        out.flush()
    except BrokenPipeError:
        return 2
    return 2 if view["blocked_sources"] else 0


def _quiet_stdout():
    """Send any further output to /dev/null, so the interpreter's exit flush cannot fail."""
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        if sys.stdout is not None:
            os.dup2(null, sys.stdout.fileno())
        else:
            sys.stdout = os.fdopen(null, "w")
    except (OSError, ValueError, AttributeError):
        pass


def run_main():
    """Run main and return its code. A closed or broken stdout never changes a code main
    returned and never prints a traceback: printing that fails before main returns is exit 2."""
    if sys.stdout is None:  # Started with stdout closed (>&-).
        _quiet_stdout()
    try:
        code = main()
    except SystemExit as exc:  # argparse: --help, bad arguments.
        code = exc.code if isinstance(exc.code, int) else 2
    except BrokenPipeError:
        _quiet_stdout()
        return 2
    except (Exception, KeyboardInterrupt) as exc:
        try:
            print(f"BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        except Exception:
            pass
        code = 2
    try:
        sys.stdout.flush()
    except Exception:
        _quiet_stdout()
    return code


if __name__ == "__main__":
    sys.exit(run_main())
