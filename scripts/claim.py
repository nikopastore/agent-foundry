#!/usr/bin/env python3
"""Claims: one writer per repository file set, across accounts, hosts and sessions.

A claim says: this holder edits these paths in this repository until this time.
Claims live in $FOUNDRY_OVERLAY/state/claims/, one JSON file each. Every command
takes a lock on that folder first, so two sessions cannot take the same paths.

Commands:
  take     --repo R --ticket T --path P [--path P ...] --holder H [--hours N] [--branch B]
  renew    --repo R --ticket T --holder H [--hours N]
  release  --repo R --ticket T --holder H
  check    --repo R --path P [--path P ...] [--holder H]
  list     [--repo R] [--all]

Paths are relative to the repository root: a file, or a folder that covers everything
under it. "." is the whole repository. Paths are literal: "*" and "?" are refused, and
brackets and parentheses (as in app/[id]/page.tsx) are ordinary characters.
Repository names are compared without case, as GitHub does.

Exit codes:
  0  Done, or (check) no other holder has these paths.
  1  Refused: another holder has an overlapping claim, or the claim is not yours.
  2  BLOCKED: the command could not run, or the claim folder holds a file it cannot read.
     Report this as BLOCKED, never as a pass.
"""
import argparse
import datetime
import fcntl
import hashlib
import json
import os
import pathlib
import re
import sys
import tempfile
import time

DEFAULT_HOURS = 8
MIN_HOURS = 1 / 60
MAX_HOURS = 72
LOCK_WAIT = 30  # Seconds to wait for the claim folder lock before BLOCKED.
REPO = re.compile(r"^[a-z0-9][a-z0-9_.-]*/[a-z0-9_][a-z0-9_.-]*$")
TICKET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
HOLDER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@:+-]{0,119}$")
GLOB = set("*?")
FIELDS = ("repo", "ticket", "paths", "holder", "branch", "taken_at", "expires_at")
CLAIM_NAME = re.compile(r"^[0-9a-f]{40}\.json$")
TEMP_NAME = re.compile(r"^\.claim-[A-Za-z0-9_]+\.tmp$")


class Blocked(Exception):
    pass


class Refused(Exception):
    pass


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def stamp(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_stamp(text):
    return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)


def claims_dir():
    overlay = os.environ.get("FOUNDRY_OVERLAY")
    if not overlay:
        raise Blocked("FOUNDRY_OVERLAY is not set")
    folder = pathlib.Path(overlay) / "state" / "claims"
    if not folder.is_dir():
        raise Blocked(f"claim folder does not exist: {folder}")
    return folder


def file_key(name):
    """Normalise a file name that git or GitHub reports. Never refuses a name."""
    return "/".join(p for p in name.split("/") if p not in ("", "."))


def norm_path(raw):
    """Return a normalised repository-relative path for a claim, or raise Refused."""
    text = raw.strip()
    if not text:
        raise Refused("empty path")
    if GLOB & set(text):
        raise Refused(f"'*' and '?' are not allowed, paths are literal: {raw!r}")
    if text.startswith("/") or "\\" in text or "\0" in text:
        raise Refused(f"path must be relative to the repository, with / only: {raw!r}")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise Refused(f"path must not contain '..': {raw!r}")
    return "/".join(parts) or "."


def norm_repo(raw):
    repo = raw.strip().lower()
    if not REPO.match(repo):
        raise Refused(f"repo must be owner/name: {raw!r}")
    return repo


def overlaps(a, b):
    """True when path a and path b can name the same file."""
    if a == "." or b == "." or a == b:
        return True
    return a.startswith(b + "/") or b.startswith(a + "/")


def any_overlap(paths_a, paths_b):
    return [(a, b) for a in paths_a for b in paths_b if overlaps(a, b)]


def claim_file(folder, repo, ticket):
    # A hash cannot collide the way joined names can (repo a/b with ticket c__d, and so on).
    digest = hashlib.sha1(f"{repo}\0{ticket}".encode()).hexdigest()
    return folder / f"{digest}.json"


def load_all(folder):
    """Return every claim. Anything that is not a valid claim stops the run: BLOCKED."""
    claims = []
    for path in sorted(folder.iterdir()):
        if path.name == ".lock" or TEMP_NAME.match(path.name):
            continue
        if not CLAIM_NAME.match(path.name) or not path.is_file() or path.is_symlink():
            raise Blocked(f"unexpected entry in claim folder: {path.name}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for key in FIELDS:
                data[key]
            if data["repo"] != norm_repo(data["repo"]) or not TICKET.match(data["ticket"]):
                raise ValueError("repo or ticket is not in normal form")
            if not HOLDER.match(data["holder"]):
                raise ValueError("holder is not valid")
            if not isinstance(data["paths"], list) or not data["paths"]:
                raise ValueError("paths is not a non-empty list")
            if any(p != norm_path(p) for p in data["paths"]):
                raise ValueError("a path is not in normal form")
            if claim_file(folder, data["repo"], data["ticket"]) != path:
                raise ValueError("file name does not match its repo and ticket")
            data["_expires"] = parse_stamp(data["expires_at"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError, Refused) as exc:
            raise Blocked(f"cannot read claim {path.name}: {exc}")
        data["_file"] = path
        claims.append(data)
    return claims


def write_claim(path, data):
    clean = {k: data[k] for k in FIELDS}
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".claim-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(clean, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class Lock:
    def __init__(self, folder, name=".lock", wait=None, label="claim folder lock"):
        self.path = folder / name
        self.wait = wait
        self.label = label

    def __enter__(self):
        self.fh = open(self.path, "a")
        wait = LOCK_WAIT if self.wait is None else self.wait
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    self.fh.close()
                    raise Blocked(f"{self.label} still held after {wait:g} s")
                time.sleep(0.05)

    def __exit__(self, *exc):
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()


def hours_value(hours):
    if not (MIN_HOURS <= hours <= MAX_HOURS):
        raise Refused(f"--hours must be at least one minute ({MIN_HOURS:.4f}) and at most {MAX_HOURS}")
    return datetime.timedelta(hours=hours)


def conflicts(claims, repo, paths, holder, moment, skip=None):
    found = []
    for c in claims:
        if c["repo"] != repo or c["_expires"] <= moment or c["_file"] == skip:
            continue
        if holder is not None and c["holder"] == holder:
            continue
        pairs = any_overlap(paths, c["paths"])
        if pairs:
            found.append((c, pairs))
    return found


def describe(c):
    return f"{c['ticket']} held by {c['holder']} until {c['expires_at']} ({', '.join(c['paths'])})"


STDOUT_CLOSED = False  # Set by run_main when the process started with stdout closed.


def note(text, out):
    """Print the message of an action that is already done. A failed print never changes
    the outcome: the claim file is the result, not this line."""
    try:
        print(text, file=out)
        out.flush()
    except (OSError, ValueError, AttributeError):
        pass


def lease_end(folder, repo, ticket, moment, hours):
    end = moment + hours_value(hours)
    marker = folder.parent.parent / "outage.json"
    if marker.is_symlink():
        raise Blocked("invalid outage marker")
    if marker.exists():
        try:
            policy = json.loads(marker.read_text(encoding="utf-8"))
            if not isinstance(policy["scope"], list):
                raise ValueError
            deadline = parse_stamp(policy["expires"])
        except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
            raise Blocked("invalid outage marker") from exc
        if f"{repo}#{ticket}" not in policy["scope"]:
            raise Refused("ticket outside outage scope")
        end = min(end, deadline)
        if end <= moment:
            raise Refused("outage authorization expired")
    return end


def cmd_take(a, folder, out):
    paths = sorted({norm_path(p) for p in a.path})
    moment = now()
    with Lock(folder):
        claims = load_all(folder)
        target = claim_file(folder, a.repo, a.ticket)
        existing = next((c for c in claims if c["_file"] == target), None)
        if existing and existing["_expires"] > moment and existing["holder"] != a.holder:
            raise Refused(f"ticket already claimed: {describe(existing)}")
        found = conflicts(claims, a.repo, paths, a.holder, moment, skip=target)
        if found:
            raise Refused("overlapping claims:\n" + "\n".join("  " + describe(c) for c, _ in found))
        took_over = existing if (existing and existing["_expires"] <= moment
                                 and existing["holder"] != a.holder) else None
        data = {
            "repo": a.repo, "ticket": a.ticket, "paths": paths, "holder": a.holder,
            "branch": a.branch or "", "taken_at": stamp(moment),
            "expires_at": stamp(lease_end(folder, a.repo, a.ticket, moment, a.hours)),
        }
        write_claim(target, data)
    if took_over:
        note(f"claim: took over expired claim: {describe(took_over)}", out)
    note(f"claim: taken {a.repo} {a.ticket} until {data['expires_at']}", out)


def own_claim(folder, a, moment):
    claims = load_all(folder)
    target = claim_file(folder, a.repo, a.ticket)
    existing = next((c for c in claims if c["_file"] == target), None)
    if existing is None:
        raise Refused(f"no claim for {a.repo} {a.ticket}")
    if existing["holder"] != a.holder:
        raise Refused(f"claim is not yours: {describe(existing)}")
    return claims, existing


def cmd_renew(a, folder, out):
    moment = now()
    with Lock(folder):
        claims, existing = own_claim(folder, a, moment)
        if existing["_expires"] <= moment:
            # Someone may have taken these paths while the claim was expired.
            found = conflicts(claims, a.repo, existing["paths"], a.holder, moment, skip=existing["_file"])
            if found:
                raise Refused("claim expired and the paths are now held:\n"
                              + "\n".join("  " + describe(c) for c, _ in found))
        existing["expires_at"] = stamp(lease_end(folder, a.repo, a.ticket, moment, a.hours))
        write_claim(existing["_file"], existing)
    note(f"claim: renewed {a.repo} {a.ticket} until {existing['expires_at']}", out)


def cmd_release(a, folder, out):
    with Lock(folder):
        _, existing = own_claim(folder, a, now())
        existing["_file"].unlink()
    note(f"claim: released {a.repo} {a.ticket}", out)


def cmd_check(a, folder, out):
    paths = sorted({norm_path(p) for p in a.path})
    with Lock(folder):
        found = conflicts(load_all(folder), a.repo, paths, a.holder, now())
    if found:
        for c, _ in found:
            print(f"claim: CONFLICT {describe(c)}", file=out)
        out.flush()  # A write that fails here is BLOCKED, never a silent result.
        return 1
    print(f"claim: clear {a.repo} {' '.join(paths)}", file=out)
    out.flush()
    return 0


def cmd_list(a, folder, out):
    if STDOUT_CLOSED:
        raise Blocked("stdout is closed: the listing has nowhere to go")
    moment = now()
    with Lock(folder):
        claims = load_all(folder)
    rows = []
    for c in claims:
        if a.repo and c["repo"] != a.repo:
            continue
        expired = c["_expires"] <= moment
        if expired and not a.all:
            continue
        rows.append({k: c[k] for k in FIELDS} | {"expired": expired})
    json.dump(rows, out, indent=2, sort_keys=True)
    out.write("\n")
    out.flush()  # The listing is the result: a write that fails is BLOCKED (exit 2).


def parser():
    p = argparse.ArgumentParser(description="Claims: one writer per repository file set.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def repo(sp):
        sp.add_argument("--repo", required=True, help="owner/name")

    t = sub.add_parser("take"); repo(t)
    t.add_argument("--ticket", required=True)
    t.add_argument("--path", action="append", required=True)
    t.add_argument("--holder", required=True, help="account@host:session")
    t.add_argument("--hours", type=float, default=DEFAULT_HOURS)
    t.add_argument("--branch")
    r = sub.add_parser("renew"); repo(r)
    r.add_argument("--ticket", required=True)
    r.add_argument("--holder", required=True)
    r.add_argument("--hours", type=float, default=DEFAULT_HOURS)
    rel = sub.add_parser("release"); repo(rel)
    rel.add_argument("--ticket", required=True)
    rel.add_argument("--holder", required=True)
    c = sub.add_parser("check"); repo(c)
    c.add_argument("--path", action="append", required=True)
    c.add_argument("--holder", help="ignore this holder's own claims")
    ls = sub.add_parser("list")
    ls.add_argument("--repo")
    ls.add_argument("--all", action="store_true", help="include expired claims")
    return p


def validate(a):
    if getattr(a, "repo", None) is not None:
        a.repo = norm_repo(a.repo)
    if getattr(a, "ticket", None) is not None and not TICKET.match(a.ticket):
        raise Refused(f"--ticket has characters that are not allowed: {a.ticket!r}")
    if getattr(a, "holder", None) is not None and not HOLDER.match(a.holder):
        raise Refused(f"--holder has characters that are not allowed: {a.holder!r}")
    if getattr(a, "branch", None) and not HOLDER.match(a.branch.replace("/", "-")):
        raise Refused(f"--branch has characters that are not allowed: {a.branch!r}")


COMMANDS = {"take": cmd_take, "renew": cmd_renew, "release": cmd_release,
            "check": cmd_check, "list": cmd_list}


def main(argv=None, out=None):
    out = out or sys.stdout
    a = parser().parse_args(argv)
    try:
        validate(a)
        folder = claims_dir()
        return COMMANDS[a.cmd](a, folder, out) or 0
    except Refused as exc:
        print(f"claim: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"claim: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except (Exception, KeyboardInterrupt) as exc:  # Unexpected: BLOCKED, never a traceback.
        print(f"claim: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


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
    """Run main and return its code, never a traceback. Commands whose output is the result
    (list, check) flush inside main, so a failed write there is exit 2. For an action that was
    done (take, renew, release), a message that cannot be printed does not change its code."""
    if sys.stdout is None:  # Started with stdout closed (>&-).
        global STDOUT_CLOSED
        STDOUT_CLOSED = True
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
