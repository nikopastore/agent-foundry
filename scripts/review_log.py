#!/usr/bin/env python3
"""review-log: the only writer of the review log (schemas/review-log.md).

  review_log.py add --repo OWNER/NAME --branch B --sha <40 hex> --tier T2 --round 1
                    --author-family F --reviewer-family F --saw diff [--saw ...]
                    [--lens L ...] --blocker N --major N --minor N --scope as_asked
                    --outcome approve|changes|blocked|owner-accepted
                    [--pr N] [--decision ID] [--at <UTC ISO-8601>]
  review_log.py set-pr --repo OWNER/NAME --sha <40 hex> --pr N
  review_log.py check

The log is $FOUNDRY_OVERLAY/reviews/reviews.jsonl. It is append-only: no command changes
or removes a line. `add` appends one checked line. `set-pr` appends a copy of the latest
line for that commit with the pull request number filled in. `check` reads every line and
lists each one that a reader cannot use.

An `owner-accepted` line records that the owner accepted the open findings of the latest
review of that commit. It must carry `--decision`, the id of the owner's recorded decision.

Exit 0 done. Exit 1 REFUSED (bad or missing input, nothing written). Exit 2 BLOCKED (the log could not
be read or written, or `check` found a bad line).
"""
import argparse
import datetime
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import claim  # noqa: E402
from claim import Blocked, Refused  # noqa: E402

OUTCOMES = ("approve", "changes", "blocked", "owner-accepted")
PASSING = ("approve", "owner-accepted")
CAPPED_OUTCOMES = ("approve", "changes")
MAX_REVIEW_ROUNDS = 2
MISTAKE_CODES = (
    "secret-leak",
    "no-tests",
    "tautological-test",
    "failing-tests-unfixed",
    "security-defect",
    "scope-creep",
    "invented-primitive",
    "missing-deliverable",
    "unverified-claim",
    "tier-understated",
    "other",
)
SHA = re.compile(r"[0-9a-f]{40}")
TIER = re.compile(r"T[0-3]")
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/#-]{0,119}")
AUTHOR_VIEW = ("transcript", "summary", "rationale", "reasoning")
SEVERITIES = ("blocker", "major", "minor")
STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def parse_time(text):
    """Read a time from an older line: a date alone, a Z suffix or an offset."""
    text = text.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        text += "T00:00:00+00:00"
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    moment = datetime.datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError(f"time has no zone: {text}")
    return moment.astimezone(datetime.timezone.utc)


class Already(Exception):
    """The log already says what the command would write."""


def log_path():
    overlay = os.environ.get("FOUNDRY_OVERLAY")
    if not overlay:
        raise Blocked("FOUNDRY_OVERLAY is not set")
    folder = pathlib.Path(overlay) / "reviews"
    if not folder.is_dir():
        raise Blocked(f"review folder does not exist: {folder}")
    return folder / "reviews.jsonl"


def _word(row, key):
    value = row.get(key)
    if not isinstance(value, str) or not WORD.fullmatch(value):
        raise Refused(f"{key} must be one plain word: {value!r}")


def _words(row, key, need):
    value = row.get(key)
    if not isinstance(value, list) or any(not isinstance(v, str) or not WORD.fullmatch(v) for v in value):
        raise Refused(f"{key} must be a list of plain words: {value!r}")
    if need and not value:
        raise Refused(f"{key} must not be empty")


def check_row(row):
    """Refuse a line that does not follow schemas/review-log.md. Return it unchanged."""
    if not isinstance(row, dict):
        raise Refused("line is not an object")
    if not isinstance(row.get("at"), str) or not STAMP.fullmatch(row["at"]):
        raise Refused(f"at must be UTC, YYYY-MM-DDTHH:MM:SSZ: {row.get('at')!r}")
    try:
        moment = claim.parse_stamp(row["at"])
    except ValueError:
        raise Refused(f"at is not a real time: {row['at']!r}")
    if moment > claim.now() + datetime.timedelta(minutes=5):
        raise Refused(f"at is in the future: {row['at']!r}")
    if not isinstance(row.get("repo"), str) or row["repo"].lower() != claim.norm_repo(row["repo"]):
        raise Refused(f"repo must be owner/name: {row.get('repo')!r}")
    if (not isinstance(row.get("branch"), str) or not row["branch"]
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in row["branch"])):
        raise Refused(f"branch must be a branch name: {row.get('branch')!r}")
    pr = row.get("pr")
    if pr is not None and (isinstance(pr, bool) or not isinstance(pr, int) or pr < 1):
        raise Refused(f"pr must be null or a pull request number: {pr!r}")
    if not isinstance(row.get("sha"), str) or not SHA.fullmatch(row["sha"]):
        raise Refused(f"sha must be the full 40-character commit id, lower case: {row.get('sha')!r}")
    if not isinstance(row.get("tier"), str) or not TIER.fullmatch(row["tier"]):
        raise Refused(f"tier must be T0, T1, T2 or T3: {row.get('tier')!r}")
    rnd = row.get("round")
    if isinstance(rnd, bool) or not isinstance(rnd, int) or rnd < 1:
        raise Refused(f"round must be a whole number, 1 or more: {rnd!r}")
    _word(row, "author_family")
    _word(row, "reviewer_family")
    _words(row, "reviewer_saw", need=True)
    seen = [v for v in row["reviewer_saw"] if any(a in v.lower() for a in AUTHOR_VIEW)]
    if seen:
        raise Refused(f"reviewer_saw must never hold the author's account of the change: {seen}")
    _words(row, "lenses", need=False)
    findings = row.get("findings")
    if not isinstance(findings, dict) or sorted(findings) != sorted(SEVERITIES):
        raise Refused(f"findings must be counts for {', '.join(SEVERITIES)}: {findings!r}")
    for key in SEVERITIES:
        if isinstance(findings[key], bool) or not isinstance(findings[key], int) or findings[key] < 0:
            raise Refused(f"findings.{key} must be a count: {findings[key]!r}")
    _word(row, "scope")
    if row.get("outcome") not in OUTCOMES:
        raise Refused(f"outcome must be one of {', '.join(OUTCOMES)}: {row.get('outcome')!r}")
    if row["outcome"] == "owner-accepted":
        _word(row, "decision")
    elif "decision" in row:
        raise Refused("decision belongs only on an owner-accepted line")
    if row["outcome"] == "approve" and findings["blocker"]:
        raise Refused("an approve line cannot count a blocker")
    if "owner_approved" in row:
        _word(row, "owner_approved")
    if "mistakes" in row:
        mistakes = row["mistakes"]
        if not isinstance(mistakes, list) or any(m not in MISTAKE_CODES for m in mistakes):
            raise Refused(f"mistakes must be a list from {', '.join(MISTAKE_CODES)}: {mistakes!r}")
    return row


def read_minimal(path):
    """Return (rows, bad). A row has what a gate needs: repo, sha, outcome, branch and
    `_at`, plus `_n`, its line number: the order of writing, which is what "latest" means. `bad` lists every line that lacks one of those."""
    rows, bad = [], []
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return rows, bad
    except OSError as exc:
        raise Blocked(f"cannot read the review log: {exc}")
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
            if not isinstance(r, dict):
                raise TypeError("not an object")
            r["_repo"] = claim.norm_repo(str(r["repo"]))
            r["_sha"] = str(r["sha"]).lower()
            if not re.fullmatch(r"[0-9a-f]{7,40}", r["_sha"]):
                raise ValueError(f"sha is not a commit id: {r['sha']!r}")
            if r.get("outcome") not in OUTCOMES:
                raise ValueError(f"outcome {r.get('outcome')!r} is not one of {list(OUTCOMES)}")
            r["_at"] = parse_time(str(r["at"]))
            r["_n"] = n
        except (ValueError, KeyError, TypeError, AttributeError, Refused) as exc:
            bad.append(f"line {n}: {exc}")
            continue
        rows.append(r)
    return rows, bad


def append(path, row, before=None):
    """Append one line. `before(rows)` runs on the current log inside the lock and may refuse."""
    with claim.Lock(path.parent, name=".reviews.lock", label="review log lock"):
        if before:
            before(*read_minimal(path))
        line = json.dumps(row, sort_keys=False, ensure_ascii=True)
        try:
            tail = b""
            if path.exists() and path.stat().st_size:
                with open(path, "rb") as fh:
                    fh.seek(-1, os.SEEK_END)
                    tail = fh.read(1)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(("\n" if tail not in (b"", b"\n") else "") + line + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as exc:
            raise Blocked(f"cannot write the review log: {exc}")


def cmd_add(a, path, out):
    row = {"at": a.at or claim.stamp(claim.now()), "repo": a.repo, "branch": a.branch, "pr": a.pr,
           "sha": a.sha, "tier": a.tier, "round": a.round, "author_family": a.author_family,
           "reviewer_family": a.reviewer_family, "reviewer_saw": a.saw, "lenses": a.lens or [],
           "findings": {"blocker": a.blocker, "major": a.major, "minor": a.minor},
           "scope": a.scope, "outcome": a.outcome}
    if a.decision is not None:
        row["decision"] = a.decision
    if a.owner_approved is not None:
        row["owner_approved"] = a.owner_approved
    if a.mistake:
        row["mistakes"] = a.mistake
    check_row(row)
    capped = a.outcome in CAPPED_OUTCOMES and not a.owner_approved
    if capped and a.round > MAX_REVIEW_ROUNDS:
        raise Refused(
            f"review round {a.round} exceeds max review rounds ({MAX_REVIEW_ROUNDS}); "
            "stop and escalate to owner to re-scope/split, or pass --owner-approved <decision-id>"
        )
    repo = claim.norm_repo(a.repo)

    def before(rows, bad):
        if a.outcome == "owner-accepted":
            if bad:
                raise Blocked("the review log has lines that cannot be read: " + "; ".join(bad[:5]))
            mine = [r for r in rows if r["_repo"] == repo and r["_sha"] == a.sha]
            if not mine or max(mine, key=lambda r: r["_n"])["outcome"] not in ("changes", "blocked"):
                raise Refused("owner-accepted needs the last review line for the same commit to be "
                              "changes or blocked")
            return
        if not capped:
            return
        changes_since_reset = 0
        for r in rows:
            if r["_repo"] != repo or r.get("branch") != a.branch or r.get("amends"):
                continue
            if r["outcome"] in PASSING or r.get("owner_approved"):
                changes_since_reset = 0
            elif r["outcome"] == "changes":
                changes_since_reset += 1
        if changes_since_reset >= MAX_REVIEW_ROUNDS:
            raise Refused(
                f"branch {a.branch!r} already has {changes_since_reset} consecutive changes reviews "
                f"(max {MAX_REVIEW_ROUNDS}); stop and escalate to owner to re-scope/split, "
                "or pass --owner-approved <decision-id>"
            )

    append(path, row, before)
    claim.note(f"review-log: added {a.outcome} {a.repo} {a.sha[:12]} round {a.round}", out)
    return 0


def cmd_set_pr(a, path, out):
    if not SHA.fullmatch(a.sha):
        raise Refused(f"sha must be the full 40-character commit id, lower case: {a.sha!r}")
    if a.pr < 1:
        raise Refused(f"pr must be a pull request number: {a.pr!r}")
    repo = claim.norm_repo(a.repo)
    made = {}

    def before(rows, bad):
        if bad:
            raise Blocked("the review log has lines that cannot be read: " + "; ".join(bad[:5]))
        mine = [r for r in rows if r["_repo"] == repo and r["_sha"] == a.sha]
        if not mine:
            raise Refused(f"no review line for {a.repo} {a.sha[:12]}")
        latest = max(mine, key=lambda r: r["_n"])
        if latest.get("pr") == a.pr:
            raise Already()
        if latest.get("pr") is not None:
            raise Refused(f"the latest line for that commit already names pull request {latest['pr']}")
        row = {k: v for k, v in latest.items() if not k.startswith("_")}
        row["pr"] = a.pr
        row["amends"] = "pr"
        made.update(check_row(row))

    try:
        append(path, made, before)
    except Already:
        claim.note(f"review-log: already pull request {a.pr}", out)
        return 0
    claim.note(f"review-log: {a.repo} {a.sha[:12]} is pull request {a.pr}", out)
    return 0


def cmd_check(a, path, out):
    rows, bad = read_minimal(path)
    loose = 0
    for r in rows:
        try:
            check_row({k: v for k, v in r.items() if not k.startswith("_")})
        except Refused:
            loose += 1
    for text in bad:
        print(f"review-log: BAD {text}", file=out)
    print(f"review-log: {len(rows)} usable lines, {len(bad)} bad, {loose} older lines not in the full schema",
          file=out)
    out.flush()
    return 2 if bad else 0


def parser():
    p = argparse.ArgumentParser(description="Review log: the one writer.")
    sub = p.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("--repo", required=True)
    add.add_argument("--branch", required=True)
    add.add_argument("--pr", type=int)
    add.add_argument("--sha", required=True)
    add.add_argument("--tier", required=True)
    add.add_argument("--round", type=int, required=True)
    add.add_argument("--author-family", required=True)
    add.add_argument("--reviewer-family", required=True)
    add.add_argument("--saw", action="append", required=True)
    add.add_argument("--lens", action="append")
    add.add_argument("--blocker", type=int, required=True)
    add.add_argument("--major", type=int, required=True)
    add.add_argument("--minor", type=int, required=True)
    add.add_argument("--scope", required=True)
    add.add_argument("--outcome", required=True)
    add.add_argument("--decision")
    add.add_argument("--owner-approved")
    add.add_argument("--mistake", action="append")
    add.add_argument("--at")
    sp = sub.add_parser("set-pr")
    sp.add_argument("--repo", required=True)
    sp.add_argument("--sha", required=True)
    sp.add_argument("--pr", type=int, required=True)
    sub.add_parser("check")
    return p


COMMANDS = {"add": cmd_add, "set-pr": cmd_set_pr, "check": cmd_check}


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:  # --help is 0. A bad or missing argument is bad input: 1.
        return 0 if exc.code == 0 else 1
    try:
        return COMMANDS[a.cmd](a, log_path(), out) or 0
    except Refused as exc:
        print(f"review-log: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"review-log: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except (Exception, KeyboardInterrupt) as exc:  # Unexpected: BLOCKED, never a traceback.
        print(f"review-log: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


def run_main():
    """Run main. Output that cannot be written is BLOCKED; a line already added stays added."""
    if sys.stdout is None:  # Started with stdout closed.
        print("review-log: BLOCKED: stdout is closed", file=sys.stderr)
        return 2
    code = main()
    try:
        sys.stdout.flush()
    except (OSError, ValueError, AttributeError):
        code = 2
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError, AttributeError):
            pass
    return code


if __name__ == "__main__":
    sys.exit(run_main())
