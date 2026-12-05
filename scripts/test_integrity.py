#!/usr/bin/env python3
"""test-integrity: block deleted, skipped, or weakened tests in a branch diff.

  test_integrity.py check --repo-dir DIR --base REF --head <40 hex>
                          [--allow-test-deletion ID]

Exit 0 PASS. Exit 1 REFUSED (test integrity violation). Exit 2 BLOCKED.
"""
import argparse
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import foundry_gate as fg  # noqa: E402
from claim import Blocked, Refused  # noqa: E402

TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:test_[^/]+\.py|[^/]+_test\.py|[^/]+\.(?:test|spec)\.[cm]?[jt]sx?)$|(?:^|/)__tests__/"
)
SKIP_MARKERS = (
    ("unittest-skip", re.compile(r"@unittest\.skip\b|unittest\.skip\(")),
    ("expected-failure", re.compile(r"@unittest\.expectedFailure\b")),
    ("pytest-skip", re.compile(r"@pytest\.mark\.(?:skip|skipif|xfail)\b|pytest\.skip\(")),
    ("js-skip", re.compile(r"\b(?:test|it|describe)\.skip\s*\(|\bx(?:it|describe|test)\s*\(")),
    ("js-only", re.compile(r"\b(?:test|it|describe)\.only\s*\(")),
)
TEST_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+test_|^\s*(?:test|it)\s*\(", re.M)


def is_test_file(path):
    return bool(TEST_FILE_RE.search(path))


def count_test_defs(text):
    return len(TEST_DEF_RE.findall(text))


def check_integrity(a, out):
    if not fg.SHA.fullmatch(a.head):
        raise Refused(f"--head must be 40-hex commit id: {a.head!r}")
    if a.allow_test_deletion is not None and not a.allow_test_deletion.strip():
        raise Refused("--allow-test-deletion cannot be empty")
    folder = fg.repo_dir_of(a.repo_dir)
    base_sha = fg.resolve_base(folder, a.base)
    if not fg.has_commit(folder, a.head):
        raise Blocked(f"cannot read commit {a.head[:12]}")
    root = fg.merge_base(folder, base_sha, a.head)
    if not root:
        raise Blocked(f"no merge base for {a.head[:12]} and {a.base}")

    raw_ns = fg.git(folder, "diff", "--name-status", "-z", "--no-renames",
                    "--no-ext-diff", "--no-textconv", root, a.head)
    if raw_ns is None:
        raise Blocked("cannot list changed files")
    tokens = [t for t in raw_ns.decode("utf-8", "surrogateescape").split("\0") if t]
    pairs = [(tokens[i], tokens[i + 1]) for i in range(0, len(tokens) - 1, 2)]

    findings = []
    for status, rel in pairs:
        if not is_test_file(rel):
            continue
        code = status[:1]
        if code == "D":
            if not a.allow_test_deletion:
                findings.append((rel, 0, "deleted-test-file"))
            continue
        diff_raw = fg.git(folder, "diff", "-U0", "--no-ext-diff", "--no-textconv",
                          root, a.head, "--", rel)
        if diff_raw is None:
            raise Blocked(f"cannot read diff for {rel}")
        cur_line = 0
        for line in diff_raw.decode("utf-8", "replace").splitlines():
            if line.startswith("@@"):
                m = re.search(r"\+(\d+)", line)
                cur_line = int(m.group(1)) if m else 0
                continue
            if line.startswith("+") and not line.startswith("+++"):
                added = line[1:]
                for rule, rx in SKIP_MARKERS:
                    if rx.search(added):
                        findings.append((rel, cur_line, rule))
                cur_line += 1
        if code == "M" and not a.allow_test_deletion:
            before_b = fg.git(folder, "show", f"{root}:{rel}")
            after_b = fg.git(folder, "show", f"{a.head}:{rel}")
            if before_b is not None and after_b is not None:
                before_n = count_test_defs(before_b.decode("utf-8", "replace"))
                after_n = count_test_defs(after_b.decode("utf-8", "replace"))
                if after_n < before_n:
                    findings.append((rel, 0, f"test-count-decreased ({before_n} -> {after_n})"))

    for rel, ln, rule in findings[:50]:
        print(f"test-integrity: FAIL {rel}:{ln} {rule}", file=out)
    if findings:
        print(f"test-integrity: REFUSED {len(findings)} test integrity violation(s)", file=out)
        out.flush()
        return 1
    print("test-integrity: PASS", file=out)
    out.flush()
    return 0


def parser():
    p = argparse.ArgumentParser(description="Detect deleted, skipped, or weakened tests in a diff.")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--repo-dir", required=True)
    c.add_argument("--base", required=True)
    c.add_argument("--head", required=True)
    c.add_argument("--allow-test-deletion")
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        return check_integrity(a, out)
    except Refused as exc:
        print(f"test-integrity: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"test-integrity: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"test-integrity: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
