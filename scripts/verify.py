#!/usr/bin/env python3
"""The verify command for this repository. Run it from any folder: python3 scripts/verify.py

It runs every check, prints one line for each, then a VERIFIED and NOT CHECKED block
that a report can copy. A check that passes prints one line. A check that fails prints
only its last lines of output.

Exit codes:
  0  Every check passed.
  1  At least one check failed, and every check could run.
  2  At least one check could not run. Report this as BLOCKED, never as a pass.
"""
import sys

if __name__ == "__main__":  # Before any other import: no file in scripts/ or here runs inside verify.
    # Python put this script's folder (scripts/) first on sys.path. Remove it and the current folder.
    sys.path[:] = [p for p in sys.path[0 if sys.flags.safe_path else 1:] if p not in ("", ".")]

import errno
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
PASS, FAIL, BLOCKED = "PASS", "FAIL", "BLOCKED"
TAIL = 25  # Lines of a failed check's output to print.
VENDORED = "asd-ste100"
# Line limits for the text agents load. The limit keeps "agents load little" true.
# A file may also hold at most BYTES_PER_LINE bytes for each line of its limit.
# To raise a limit, change it here in the same commit and say why in the message.
LIMITS = (
    ("core/FACTORY-CORE.md", 40),
    ("core/tiers.md", 40),
    ("agents/*.md", 40),
    ("skills/*/SKILL.md", 60),
)
BYTES_PER_LINE = 120
FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)


def timeout():
    """Seconds one check may run: VERIFY_TIMEOUT, or 600 when unset or empty."""
    value = float(os.environ.get("VERIFY_TIMEOUT") or "600")
    if not value > 0:
        raise ValueError(f"VERIFY_TIMEOUT must be a positive number, not {value!r}")
    return value


def run(args, root):
    """Run a command in root. Return (exit code or None when it could not run, output)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        done = subprocess.run(
            args, cwd=root, env=env, stdin=subprocess.DEVNULL, timeout=timeout(),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False,
        )
    except subprocess.TimeoutExpired:
        return None, f"timed out after {timeout():g} s"
    except OSError as exc:
        return None, f"cannot run: {exc}"
    return done.returncode, done.stdout.decode("utf-8", "backslashreplace")


def kit_files(root, pattern):
    """Files that match pattern under root, without the vendored skill."""
    return sorted(p for p in root.glob(pattern) if VENDORED not in p.relative_to(root).parts)


# Runs the tests and writes the runner's own counts to the file named in argv[1]. Verify reads
# the counts from that file, never from printed text, because a test can print anything.
RUNNER = """
import json, sys, unittest
suite = unittest.defaultTestLoader.discover("scripts", "test_*.py")
result = unittest.TextTestRunner(verbosity=1).run(suite)
counts = {
    "run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
    "skipped": [[test.id(), reason] for test, reason in result.skipped],
    "expected failures": len(result.expectedFailures), "unexpected successes": len(result.unexpectedSuccesses),
}
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    json.dump(counts, handle)
"""
COUNT_KEYS = ("run", "failures", "errors", "expected failures", "unexpected successes")


def probe_absent(path):
    """True only when the operating system says path does not exist (ENOENT)."""
    try:
        os.stat(path)
    except OSError as exc:
        return exc.errno == errno.ENOENT
    return False


def refuses_non_utf8_names():
    """True when the file system of the temporary folder refuses a file name that is not UTF-8."""
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.close(os.open(os.path.join(os.fsencode(tmp), b"verify-\xff"), os.O_WRONLY | os.O_CREAT | os.O_EXCL))
        except OSError as exc:
            return exc.errno == errno.EILSEQ
        return False


# Host facts that a test may need. Verify checks each fact itself, on this host.
FULL, PROC, UTF8 = "no /dev/full", "no /proc/self/cwd", "the file system refuses a name that is not UTF-8"
NODE = "no node on PATH"
FACTS = {FULL: lambda: probe_absent("/dev/full"), PROC: lambda: probe_absent("/proc/self/cwd"),
         UTF8: refuses_non_utf8_names, NODE: lambda: shutil.which("node") is None}
MAC = "macOS file systems refuse names that are not UTF-8"
NEEDS_NODE = "needs node on PATH"
# The only skips verify tolerates: (test id, the skip reason the runner reports, the host fact).
# A skip is tolerated only when all three match and verify confirms the fact on this host.
# Nothing outside this file changes this list: no variable, option or file. Edit it here.
PLATFORM_SKIPS = (
    ("test_claim.OutputTest.test_check_conflict_to_full_disk_is_blocked", "needs /dev/full", FULL),
    ("test_claim.OutputTest.test_list_and_check_to_full_disk_are_blocked", "needs /dev/full", FULL),
    ("test_acceptance.AcceptanceTest.test_broken_stdout_exits_two", "needs /dev/full", FULL),
    ("test_verify.VerifyTest.test_script_with_broken_stdout_exits_two", "needs /dev/full", FULL),
    ("test_ste_report.SteReportTest.test_buffered_stdout_error_blocked", "needs /dev/full (Linux)", FULL),
    ("test_ste_report.SteReportTest.test_cwd_dependent_symlink_blocked", "needs /proc/self/cwd (Linux)", PROC),
    ("test_ste_report.SteReportTest.test_non_utf8_missing_name_no_traceback", MAC, UTF8),
    ("test_ste_report.SteReportTest.test_non_utf8_name_no_traceback", MAC, UTF8),
    ("test_foundry_gate.ReviewLog.test_output_that_cannot_be_written_is_exit_2", "no /dev/full on this host", FULL),
    ("test_comment_only.CheckReviewTest.test_typescript_file_goes_through_the_printer", NEEDS_NODE, NODE),
    ("test_comment_only.CheckFailTest.test_typescript_directives_and_licence_lines_are_never_removed", NEEDS_NODE, NODE),
    ("test_comment_only.CheckFailTest.test_typescript_printer_difference", NEEDS_NODE, NODE),
    ("test_comment_only.CheckFailTest.test_typescript_base_parse_error_is_blocked", NEEDS_NODE, NODE),
    ("test_comment_only.ScopeTest.test_a_reindented_base_comment_is_out_of_scope", NEEDS_NODE, NODE),
    ("test_comment_only.BlockedTest.test_typescript_crash", NEEDS_NODE, NODE),
)


def check_tests(root, facts=FACTS):
    command = "python3 -m unittest discover -s scripts -p 'test_*.py'"
    with tempfile.TemporaryDirectory() as tmp:
        counts_file = os.path.join(tmp, "counts.json")
        code, out = run([sys.executable, "-c", RUNNER, counts_file], root)
        if code is None:
            return BLOCKED, out, command
        try:
            with open(counts_file, encoding="utf-8") as handle:
                counts = json.load(handle)
            skipped = counts["skipped"]
            if not (type(skipped) is list and all(type(counts[key]) is int and counts[key] >= 0 for key in COUNT_KEYS) and all(
                    type(s) is list and len(s) == 2 and {type(x) for x in s} == {str} for s in skipped)):
                raise ValueError("a count is not a whole number, or skipped is not a list of [test id, reason]")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return BLOCKED, f"the test runner left no valid counts ({exc}), exit {code}\n{out}", command
    if counts["run"] == 0:
        return BLOCKED, "the test runner found 0 tests\n" + out, command
    listed = {test_id: (reason, fact) for test_id, reason, fact in PLATFORM_SKIPS}
    problems, tolerated = [], []
    for test_id, reason in skipped:
        want, fact = listed.get(test_id, (None, None))
        if want is None or reason != want:  # A fact check that crashes makes this check BLOCKED.
            problems.append(f"skipped, not in PLATFORM_SKIPS with this reason: {test_id} ({reason!r})")
        elif facts[fact]() is True:
            tolerated.append((test_id, fact))
        else:
            problems.append(f"skipped, but verify cannot confirm {fact!r} on this host: {test_id}")
    bad = ", ".join(f"{key}={counts[key]}" for key in COUNT_KEYS[1:] if counts[key])
    if bad or problems:
        # A skipped test, an expected failure and an unexpected success did not run and pass.
        lines = [f"the runner reported: {bad}."] if bad else []
        lines += problems + ["A test that does not run and pass is not a pass.", out]
        return FAIL, "\n".join(lines), command
    if not tolerated:
        return PASS, f"{counts['run']} tests ran, 0 skipped", command
    names = ", ".join(test_id for test_id, _ in tolerated)
    notes = tuple(f"not run on this host: {test_id} ({fact})" for test_id, fact in tolerated)
    detail = f"{counts['run'] - len(tolerated)} tests ran, {len(tolerated)} skipped by PLATFORM_SKIPS: {names}"
    return PASS, detail, command, notes


def check_frontmatter(root):
    command = "frontmatter check in scripts/verify.py"
    files = kit_files(root, "agents/*.md") + kit_files(root, "skills/*/SKILL.md")
    if not files:
        return BLOCKED, "no agent or skill files found", command
    bad = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return BLOCKED, f"cannot read {rel}: {exc}", command
        block = FRONTMATTER.match(text)
        if not block:
            bad.append(f"{rel}: no frontmatter block. Start the file with ---, name and description, then ---.")
            continue
        for key in ("name", "description"):
            if not re.search(rf"^{key}: \S", block.group(1), re.M):
                bad.append(f"{rel}: frontmatter has no '{key}'. Add a line '{key}: <text>'.")
    if bad:
        return FAIL, "\n".join(bad), command
    return PASS, f"{len(files)} files", command


def check_sizes(root):
    command = "size check in scripts/verify.py"
    seen, bad = 0, []
    for pattern, limit in LIMITS:
        files = kit_files(root, pattern)
        if not files:
            return BLOCKED, f"no file matches {pattern}", command
        for path in files:
            rel = path.relative_to(root).as_posix()
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                return BLOCKED, f"cannot read {rel}: {exc}", command
            seen += 1
            lines, size = len(text.splitlines()), len(text.encode("utf-8"))
            if lines > limit:
                bad.append(f"{rel}: {lines} lines, the limit is {limit}. Remove text or move it to a skill.")
            if size > limit * BYTES_PER_LINE:
                bad.append(f"{rel}: {size} bytes, the limit is {limit * BYTES_PER_LINE}. Remove text or move it to a skill.")
    if bad:
        return FAIL, "\n".join(bad), command
    return PASS, f"{seen} files inside their size limits", command


def check_ste(root):
    command = "python3 -P scripts/ste-report.py"  # -P: no file in scripts/ can shadow a module.
    code, out = run([sys.executable, "-P", "scripts/ste-report.py"], root)
    summary = re.search(r"^ste-report: (\d+ files, \d+ findings.*)$", out, re.M)
    if code == 0 and summary:
        return PASS, summary.group(1) + " (report-only, vendored checksums match)", command
    # ste-report.py never fails on findings. Anything else means it could not run.
    return BLOCKED, out.strip() or f"exit {code} with no summary line", command


CHECKS = (
    ("unit tests", check_tests),
    ("frontmatter", check_frontmatter),
    ("context size", check_sizes),
    ("writing report", check_ste),
)


def verify(root=ROOT, checks=CHECKS, out=sys.stdout):
    results = []
    for name, check in checks:
        try:
            state, detail, command, *rest = check(root)
            (notes,) = rest or ((),)  # A check may add lines for NOT CHECKED.
            notes = tuple(str(note) for note in notes)
        except Exception as exc:  # A check that crashes could not run.
            state, detail, command, notes = BLOCKED, f"crashed: {type(exc).__name__}: {exc}", name, ()
        if state not in (PASS, FAIL, BLOCKED):
            state, detail = BLOCKED, f"check returned an unknown state {state!r}"
        results.append((name, state, detail, command, notes))
        if state == PASS:
            print(f"{PASS} {name}: {detail}", file=out)
        else:
            lines = detail.strip().splitlines() or ["no output"]
            print(f"{state} {name}:", file=out)
            for line in lines[-TAIL:]:
                print(f"  {line}", file=out)
    print(file=out)
    print("VERIFIED", file=out)
    passed = [r for r in results if r[1] == PASS]
    for name, _, detail, command, _ in passed:
        print(f"- {name}: {detail} · `{command}`", file=out)
    if not passed:
        print("- nothing", file=out)
    print("NOT CHECKED", file=out)
    for name, state, _, command, notes in results:
        if state != PASS:
            print(f"- {name}: {state} · `{command}`", file=out)
        for note in notes:
            print(f"- {name}: {note}", file=out)
    print("- anything this command does not run: behaviour of an agent that loads these files", file=out)
    states = {r[1] for r in results}
    if not results or BLOCKED in states:
        code = 2
    elif FAIL in states:
        code = 1
    else:
        code = 0
    word = {0: "passed", 1: "FAILED", 2: "BLOCKED"}[code]
    print(f"verify: {word} ({len(passed)} of {len(results)} checks passed)", file=out)
    return code


def main():
    try:
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(errors="backslashreplace")
        code = verify()
        sys.stdout.flush()  # A buffered write error shows here, not after exit.
        return code
    except Exception as exc:  # Any unexpected failure is BLOCKED, never a traceback.
        try:
            print(f"verify: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(2)


if __name__ == "__main__":
    sys.exit(main())
