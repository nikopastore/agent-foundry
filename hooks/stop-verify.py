#!/usr/bin/env python3
"""Stop hook: run the repository's verify command before an agent ends its turn.

Opt-in. Not registered by this kit. See hooks/README.md for the known limits.

The agent harness gives a JSON object on stdin with "session_id" and "cwd".
Exit 0 lets the turn end. Exit 2 sends the agent back to work with the text on stderr.

- The verify command is scripts/verify.py in the git repository that holds "cwd".
  When git says "cwd" is not in a repository, or the repository has no scripts/verify.py,
  there is nothing to run and the turn ends. Any other git error is a failed round.
- Verify passes: the turn ends and the round count goes back to 0.
- Verify fails, is blocked, times out or cannot start: a failed round. The hook exits 2
  with the output for the first ROUNDS failed rounds of a session. On the next failed
  round it exits 2 once more and tells the agent to stop and report to the owner. On the
  round after that the turn ends and the count goes back to 0.
- The hook cannot read its input, or cannot write the round count: exit 2 every time,
  with no limit. A hook that cannot run must not pass. The owner must fix the cause.
"""
import json
import os
import pathlib
import re
import subprocess
import sys

ROUNDS = 3
TAIL = 60  # Lines of verify output to give back to the agent.


def timeout():
    """Seconds verify may run: STOP_VERIFY_TIMEOUT, or 3000 when unset or empty."""
    value = float(os.environ.get("STOP_VERIFY_TIMEOUT") or "3000")
    if not value > 0:
        raise ValueError(f"STOP_VERIFY_TIMEOUT must be a positive number, not {value!r}")
    return value


def clean_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["LC_ALL"] = "C"  # The hook reads git's English error text.
    return env


def state_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return pathlib.Path(base) / "agent-foundry" / "stop-verify"


def repository(cwd):
    """The repository root that holds cwd, or None when git says there is no repository."""
    done = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "rev-parse", "--show-toplevel"],
        cwd=cwd, env=clean_env(), capture_output=True, stdin=subprocess.DEVNULL, timeout=30, check=False,
    )
    error = done.stderr.decode("utf-8", "backslashreplace").strip()
    if done.returncode == 0 and done.stdout.strip():
        return pathlib.Path(os.fsdecode(done.stdout).rstrip("\n"))
    if done.returncode == 128 and "not a git repository" in error:
        return None
    raise RuntimeError(f"git could not name the repository: exit {done.returncode}: {error}")


def run_verify(cwd):
    """Return None when there is nothing to run, else (passed, output)."""
    root = repository(cwd)
    if root is None or not (root / "scripts" / "verify.py").is_file():
        return None
    try:
        done = subprocess.run(
            [sys.executable, "scripts/verify.py"], cwd=root, env=clean_env(), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout(), check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"stop-verify: BLOCKED: verify timed out after {timeout():g} s"
    return done.returncode == 0, done.stdout.decode("utf-8", "backslashreplace")


def read_rounds(counter):
    try:
        return max(0, int(counter.read_text()))
    except (FileNotFoundError, ValueError):
        return 0  # No count, or a count that is not a number: start again at 0.


def main():
    data = json.loads(sys.stdin.read())
    session = data["session_id"]
    cwd = data["cwd"]
    if not isinstance(session, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session):
        raise ValueError("session_id is missing or has characters outside A-Z a-z 0-9 _ -")
    if not isinstance(cwd, str) or not os.path.isdir(cwd):
        raise ValueError("cwd is missing or is not a folder")
    counter = state_dir() / session
    try:
        outcome = run_verify(cwd)
    except Exception as exc:  # Verify could not start. That is a failed round.
        outcome = (False, f"stop-verify: BLOCKED: {type(exc).__name__}: {exc}")
    if outcome is None:
        return 0
    passed, output = outcome
    if passed:
        counter.unlink(missing_ok=True)
        return 0
    rounds = read_rounds(counter) + 1
    if rounds > ROUNDS + 1:
        counter.unlink(missing_ok=True)
        print("stop-verify: verify still does not pass. The turn ends. The owner decides.", file=sys.stderr)
        return 0
    counter.parent.mkdir(parents=True, exist_ok=True)
    counter.write_text(str(rounds))
    print("\n".join(output.strip().splitlines()[-TAIL:]), file=sys.stderr)
    if rounds > ROUNDS:
        print(
            f"stop-verify: verify did not pass after {ROUNDS} rounds. Do not change more files. "
            "Report to the owner: the failing output above, what you tried, and BLOCKED.",
            file=sys.stderr,
        )
    else:
        print(
            f"stop-verify: verify did not pass (round {rounds} of {ROUNDS}). "
            "Fix the cause, then run python3 scripts/verify.py. Do not weaken a check.",
            file=sys.stderr,
        )
    return 2


if __name__ == "__main__":
    try:
        code = main()
    except BaseException as exc:  # Fail closed: a hook that cannot run blocks.
        try:
            print(f"stop-verify: BLOCKED: {type(exc).__name__}: {exc}", file=sys.stderr)
        except Exception:
            pass
        code = 2
    sys.exit(code)
