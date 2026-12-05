#!/usr/bin/env python3
"""Report STE lint findings for this repository's own Markdown. Report-only.

Runs skills/asd-ste100/scripts/ste-lint.py over every tracked .md file that
exists on disk, except the vendored skill itself. Before it runs, it checks
the vendored files against the SHA-256 values in skills/asd-ste100/VENDOR.md.

Exit codes:
  0  The linter ran. Findings never change the exit code.
  2  The check could not run, or its result cannot be trusted. Report this
     as BLOCKED, never as a pass.
"""
import collections
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "asd-ste100"
LINT = SKILL / "scripts" / "ste-lint.py"
VENDOR = SKILL / "VENDOR.md"
EXCLUDE = "skills/asd-ste100/"
SUM_LINE = re.compile(r"^([0-9a-f]{64})  (\S.*)$")
OS_JUNK = {".DS_Store", "Thumbs.db"}  # Made by file managers. The linter never reads them.
PATHSPECS = [":(icase)*.md", ":(icase)*.markdown"]
FIELDS = ("file", "line", "col", "rule", "level", "match", "message")


class Blocked(Exception):
    pass


def timeout():
    """Seconds git and the linter may each run: STE_REPORT_TIMEOUT, or 300 when unset or empty."""
    value = float(os.environ.get("STE_REPORT_TIMEOUT") or "300")
    if not value > 0:
        raise Blocked(f"STE_REPORT_TIMEOUT must be a positive number, not {value!r}")
    return value


def safe(name):
    """Return a file name that prints in any locale. Bytes that are not UTF-8 show as escapes."""
    return os.fsencode(name).decode("utf-8", "backslashreplace")


def vendored_entries():
    """Return (files, symlinks) under SKILL as relative POSIX paths.

    os.walk with onerror raises on a folder it cannot read. pathlib's rglob skips it silently.
    """
    def fail(exc):
        raise Blocked(f"cannot read vendored folder: {exc}")

    files, links = set(), []
    for top, dirs, names in os.walk(SKILL, onerror=fail):
        rel_top = pathlib.Path(top).relative_to(SKILL)
        for name in dirs + names:
            if os.path.islink(os.path.join(top, name)):
                links.append((rel_top / name).as_posix())
        dirs[:] = [d for d in dirs if d != "__pycache__" and not os.path.islink(os.path.join(top, d))]
        for name in names:
            if name not in OS_JUNK and not os.path.islink(os.path.join(top, name)):
                files.add((rel_top / name).as_posix())
    return files, sorted(links)


def check_vendor():
    try:
        text = VENDOR.read_text(encoding="utf-8")
    except OSError as exc:
        raise Blocked(f"cannot read {VENDOR}: {exc}")
    sums = [m.groups() for m in map(SUM_LINE.match, text.splitlines()) if m]
    if not sums:
        raise Blocked("VENDOR.md lists no SHA-256 values")
    listed = {rel for _, rel in sums}
    present, links = vendored_entries()
    if links:
        raise Blocked("symlinks in the vendored folder: " + ", ".join(map(safe, links)))
    present.discard("VENDOR.md")
    unlisted = sorted(present - listed)
    if unlisted:
        raise Blocked("vendored files not listed in VENDOR.md: " + ", ".join(map(safe, unlisted)))
    for digest, rel in sums:
        path = SKILL / rel
        try:
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            raise Blocked(f"cannot read vendored file {rel}: {exc}")
        if actual != digest:
            raise Blocked(f"vendored file {rel} does not match VENDOR.md")


def tracked_markdown():
    # Any GIT_* variable can change the file set: GIT_DIR and GIT_INDEX_FILE (set by git
    # inside hooks) point at another index, and GIT_*_PATHSPECS change how "*.md" matches.
    # Drop them all, so git reads this repository from its own folder.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        # core.fsmonitor=false: a hook set in the user's git config can block ls-files.
        listing = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "ls-files", "-z", "--", *PATHSPECS],
            cwd=ROOT, capture_output=True, check=False, env=env,
            stdin=subprocess.DEVNULL, timeout=timeout(),
        )
    except subprocess.TimeoutExpired:
        raise Blocked(f"git ls-files timed out after {timeout():g} s")
    except OSError as exc:
        raise Blocked(f"cannot run git: {exc}")
    if listing.returncode != 0:
        raise Blocked("git ls-files failed: " + listing.stderr.decode(errors="replace").strip())
    names = [os.fsdecode(n) for n in listing.stdout.split(b"\0") if n]
    files, missing = [], []
    root = ROOT.resolve()
    for name in names:
        if name.startswith(EXCLUDE):
            continue
        path = ROOT / name
        # resolve() follows a symlink anywhere in the path, the file or any folder above it.
        if path.exists() and not path.resolve().is_relative_to(root):
            raise Blocked(f"tracked Markdown path resolves outside the repository: {safe(name)}")
        (files if path.is_file() else missing).append(name)
    if not files:
        raise Blocked("no tracked Markdown files found on disk")
    return files, missing


def run_lint(files):
    try:
        run = subprocess.run(
            [sys.executable, "-I", str(LINT), "--json", "--", *files],
            # With no file names the linter reads stdin. It must never wait on a terminal.
            cwd=ROOT, capture_output=True, check=False, stdin=subprocess.DEVNULL,
            timeout=timeout(),
        )
    except subprocess.TimeoutExpired:
        raise Blocked(f"linter timed out after {timeout():g} s")
    except OSError as exc:
        raise Blocked(f"cannot run the linter: {exc}")
    stderr = run.stderr.decode(errors="replace").strip()
    if run.returncode not in (0, 1):
        raise Blocked(f"linter exited {run.returncode}: {stderr}")
    try:
        data = json.loads(run.stdout)
        violations = data["violations"]
        if not isinstance(violations, list):
            raise TypeError(f"violations is {type(violations).__name__}, not list")
        if data["count"] != len(violations):
            raise ValueError(f"count {data['count']!r} does not match {len(violations)} violations")
        for v in violations:
            for key in FIELDS:
                v[key]
    except (ValueError, KeyError, TypeError) as exc:
        detail = stderr or f"output not valid ({exc})"
        raise Blocked(f"linter exited {run.returncode} with no valid report: {detail}")
    return violations


def main():
    try:
        code = report()
        sys.stdout.flush()  # A buffered write error shows here, not after exit.
        return code
    except Exception as exc:  # Any unexpected failure is BLOCKED, never a traceback.
        try:
            print(f"ste-report: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
            sys.stderr.flush()
        except Exception:
            pass
        # Exit now. A normal exit would flush the broken stdout again and give exit 120.
        os._exit(2)


def report():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")
    # Work from ROOT, the linter's folder too, so a path that depends on the current
    # folder (such as /proc/self/cwd) resolves the same in the check and in the linter.
    os.chdir(ROOT)
    try:
        if not LINT.is_file():
            raise Blocked(f"linter not found at {LINT}")
        check_vendor()
        files, missing = tracked_markdown()
        violations = run_lint(files)
    except Blocked as exc:
        print(f"ste-report: BLOCKED: {exc}", file=sys.stderr)
        return 2

    for v in violations:
        print(f"{safe(v['file'])}:{v['line']}:{v['col']} {v['rule']} [{v['level']}] {v['message']} [{v['match']}]")
    by_rule = collections.Counter(v["rule"] for v in violations)
    hard = sum(1 for v in violations if v["level"] == "advisory-free")
    print()
    print(f"ste-report: {len(files)} files, {len(violations)} findings, {hard} hard, {len(violations) - hard} advisory")
    for rule, n in sorted(by_rule.items()):
        print(f"  {rule}: {n}")
    for name in missing:
        print(f"ste-report: skipped (tracked, not on disk): {safe(name)}")
    print("ste-report: report-only. Findings do not fail this check.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
