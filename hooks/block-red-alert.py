#!/usr/bin/env python3
"""PreToolUse hook: block red-alert shell commands and edits to protected paths.

Reads Claude/agent harness PreToolUse JSON on stdin (`tool_name`, `tool_input`, optional `cwd`).
Exit 0 allows the tool call. Exit 2 blocks it (fail closed on parse/policy error).
"""
import functools
import json
import os
import pathlib
import re
import subprocess
import sys

SHELL_TOOLS = {"Bash", "bash", "run_command", "shell"}
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "write_file", "edit_file", "replace_file_content"}

DEFAULT_PROTECTED = [
    ".github/workflows/**",
    ".github/CODEOWNERS",
    ".claude/settings*.json",
    ".claude/hooks/**",
    "hooks/**",
    "scripts/verify.py",
    "infra/**",
    ".env*",
    "**/.env*",
]
DEFAULT_PROTECTED_ABS = [
    "~/.claude/settings*.json",
    "~/.claude/hooks/**",
]

RED_ALERT_COMMANDS = (
    (re.compile(r"\bterraform\s+(apply|destroy)\b", re.I),
     "terraform apply/destroy requires explicit owner approval"),
    (re.compile(r"\bgit\s+push\b[^\n;|&]*(?:--force(?:-with-lease)?|\s-f\b)", re.I),
     "force-push is blocked"),
    (re.compile(r"\bgit\s+push\b[^\n;|&]*\b(?:refs/heads/)?(?:main|master)\b", re.I),
     "direct push to main/master is blocked; push a feature branch and open a PR"),
    (re.compile(r"\bgit\s+reset\s+--hard\b", re.I),
     "git reset --hard can destroy uncommitted work and is blocked"),
    (re.compile(r"\bgit\s+commit\b[^\n;|&]*--no-verify\b", re.I),
     "bypassing git hooks with --no-verify is blocked"),
    (re.compile(r"\bgh\s+workflow\s+run\b[^\n;|&]*release\.yml[^\n;|&]*mode=apply\b", re.I),
     "dispatching release.yml mode=apply requires explicit owner approval"),
    (re.compile(r"\bgh\s+pr\s+merge\b[^\n;|&]*--admin\b", re.I),
     "admin merge bypasses branch protection and is blocked"),
    (re.compile(r"\bprisma\s+migrate\s+deploy\b", re.I),
     "prisma migrate deploy targets shared/prod databases and requires explicit owner approval"),
    (re.compile(r"\b(?:DROP\s+(?:DATABASE|SCHEMA|TABLE)|TRUNCATE\s+TABLE)\b", re.I),
     "destructive DDL (DROP/TRUNCATE) is blocked"),
    (re.compile(r"\brm\s+-[a-zA-Z]*[rf][a-zA-Z]*[rf][a-zA-Z]*\s+/(?:\s|$|\*)"),
     "destructive root rm -rf / is blocked"),
)


@functools.lru_cache(maxsize=256)
def _glob_regex(pattern):
    pat = "/".join(p for p in pattern.strip().replace("\\", "/").split("/") if p not in ("", "."))
    if pattern.strip().startswith("/"):
        pat = "/" + pat
    if not pat:
        return None
    parts = ["^"]
    i, n = 0, len(pat)
    while i < n:
        if pat.startswith("**/", i):
            parts.append("(?:.+/)?")
            i += 3
        elif pat[i:i + 2] == "**":
            parts.append(".*")
            i += 2
        elif pat[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(pat[i]))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def match_glob(path, pattern):
    rx = _glob_regex(pattern)
    return bool(rx and rx.match(path))


def load_policy():
    overlay = os.environ.get("FOUNDRY_OVERLAY")
    if not overlay:
        return {"protected": DEFAULT_PROTECTED, "protectedAbsolute": DEFAULT_PROTECTED_ABS}
    path = pathlib.Path(overlay) / "protected-paths.json"
    if not path.exists():
        return {"protected": DEFAULT_PROTECTED, "protectedAbsolute": DEFAULT_PROTECTED_ABS}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must be a JSON object")
    prot = data.get("protected", [])
    prot_abs = data.get("protectedAbsolute", [])
    if not isinstance(prot, list) or not isinstance(prot_abs, list):
        raise ValueError(f"{path} keys must be lists")
    return {"protected": prot, "protectedAbsolute": prot_abs}


def repo_root(cwd):
    if not cwd or not os.path.isdir(cwd):
        return None
    done = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "rev-parse", "--show-toplevel"],
        cwd=cwd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=10, check=False,
    )
    if done.returncode == 0 and done.stdout.strip():
        return os.path.realpath(done.stdout.strip())
    return os.path.realpath(cwd)


def extract_path(tool_input):
    for key in ("file_path", "path", "TargetFile", "Path"):
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def check_shell(tool_input):
    cmd = tool_input.get("command") or tool_input.get("CommandLine") or ""
    if not isinstance(cmd, str):
        return "invalid command payload"
    for pattern, reason in RED_ALERT_COMMANDS:
        if pattern.search(cmd):
            return reason
    return None


def check_write(tool_input, cwd):
    raw_path = extract_path(tool_input)
    if not raw_path:
        return None
    expanded = os.path.expanduser(raw_path)
    if not os.path.isabs(expanded) and cwd:
        expanded = os.path.join(cwd, expanded)
    resolved = pathlib.Path(os.path.realpath(expanded)).as_posix()

    policy = load_policy()
    for pat in policy["protectedAbsolute"]:
        abs_pat = pathlib.Path(os.path.realpath(os.path.expanduser(pat))).as_posix()
        # Preserve trailing glob characters that realpath keeps intact.
        if match_glob(resolved, abs_pat) or match_glob(resolved, os.path.expanduser(pat)):
            return f"protected absolute path ({pat}): {raw_path}"

    root = repo_root(cwd)
    if root:
        try:
            rel = pathlib.Path(resolved).relative_to(pathlib.Path(root)).as_posix()
        except ValueError:
            rel = None
        if rel:
            for pat in policy["protected"]:
                if match_glob(rel, pat):
                    return f"protected repository path ({pat}): {rel}"
    return None


def main(stdin_text=None):
    raw = sys.stdin.read() if stdin_text is None else stdin_text
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("hook input must be a JSON object")
    tool = data.get("tool_name", "")
    tool_input = data.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        raise ValueError("tool_input must be an object")
    cwd = data.get("cwd") or os.getcwd()

    reason = None
    if tool in SHELL_TOOLS:
        reason = check_shell(tool_input)
    elif tool in WRITE_TOOLS:
        reason = check_write(tool_input, cwd)

    if reason:
        print(f"block-red-alert: BLOCKED: {reason}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except BaseException as exc:
        print(f"block-red-alert: BLOCKED: fail-closed error: {type(exc).__name__}: {exc}", file=sys.stderr)
        code = 2
    sys.exit(code)
