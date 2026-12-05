#!/usr/bin/env python3
"""review-packet: build the blinded review packet for /review-pr.

  review_packet.py --repo-dir DIR --base REF --head <40 hex>
                   --criteria FILE --verified FILE [--out FILE]

Includes only: changed file list, `git diff base...head`, acceptance criteria,
and the author's verified-vs-assumed list. Refuses files that appear to be an
author summary, rationale or session transcript.

Exit 0 PASS. Exit 1 REFUSED. Exit 2 BLOCKED.
"""
import argparse
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import foundry_gate as fg  # noqa: E402
import secrets_guard as sg  # noqa: E402
from claim import Blocked, Refused  # noqa: E402

FORBIDDEN_NAMES = ("transcript", "rationale", "summary")
FORBIDDEN_HEADINGS = re.compile(r"^#\s*(author\s+summary|rationale|transcript)\b", re.I | re.M)


def read_safe_text(raw_path, label):
    path = pathlib.Path(raw_path)
    low = path.name.lower()
    if any(tok in low for tok in FORBIDDEN_NAMES):
        raise Refused(f"{label} filename looks like forbidden author prose: {path.name!r}")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Blocked(f"cannot read {label} file {raw_path}: {exc}")
    if FORBIDDEN_HEADINGS.search(text):
        raise Refused(f"{label} file contains forbidden author summary/rationale heading")
    if not text.strip():
        raise Refused(f"{label} file is empty: {raw_path}")
    return text.strip()


def build_packet(a):
    if not fg.SHA.fullmatch(a.head):
        raise Refused(f"--head must be a 40-character lower-case commit id: {a.head!r}")
    folder = fg.repo_dir_of(a.repo_dir)
    base_sha = fg.resolve_base(folder, a.base)
    if not fg.has_commit(folder, a.head):
        raise Blocked(f"cannot read commit {a.head[:12]} in {a.repo_dir}")
    root = fg.merge_base(folder, base_sha, a.head)
    if not root:
        raise Blocked(f"no merge base for {a.head[:12]} and {a.base}")
    criteria = read_safe_text(a.criteria, "criteria")
    verified = read_safe_text(a.verified, "verified")
    files = fg.changed_files(folder, base_sha, a.head)
    if not files:
        raise Refused(f"no changed files between {a.base} and {a.head[:12]}")
    raw_diff = fg.git(folder, "diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none",
                      root, a.head)
    if raw_diff is None:
        raise Blocked(f"cannot compute git diff for {a.head[:12]}")
    diff_text = raw_diff.decode("utf-8", "replace")
    lines = [
        "# Blinded Review Packet",
        "",
        f"- **Base:** `{a.base}` (`{base_sha}`)",
        f"- **Merge-base:** `{root}`",
        f"- **Head:** `{a.head}`",
        f"- **Changed files ({len(files)}):** " + ", ".join(f"`{f}`" for f in files),
        "",
        "## Acceptance Criteria",
        criteria,
        "",
        "## Verified vs. Assumed",
        verified,
        "",
        "## Diff",
        "```diff",
        diff_text.rstrip("\n"),
        "```",
        "",
    ]
    return sg.redact("\n".join(lines))


def parser():
    p = argparse.ArgumentParser(description="Assemble a blinded review packet.")
    p.add_argument("--repo-dir", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--criteria", required=True)
    p.add_argument("--verified", required=True)
    p.add_argument("--out")
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        packet = build_packet(a)
        if a.out:
            try:
                target = pathlib.Path(a.out)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(packet, encoding="utf-8")
            except OSError as exc:
                raise Blocked(f"cannot write {a.out}: {exc}")
            print(f"review-packet: wrote {a.out}", file=out)
        else:
            out.write(packet)
        out.flush()
        return 0
    except Refused as exc:
        print(f"review-packet: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"review-packet: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"review-packet: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
