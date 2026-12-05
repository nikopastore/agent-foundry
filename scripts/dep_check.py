#!/usr/bin/env python3
"""dep-check: gate new dependencies by tier and reject unpinned or URL specs.

  dep_check.py check --repo-dir DIR --base REF --head <40 hex> --tier T0|T1|T2|T3

Exit 0 PASS. Exit 1 REFUSED. Exit 2 BLOCKED.
"""
import argparse
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import foundry_gate as fg  # noqa: E402
from claim import Blocked, Refused  # noqa: E402

DEP_SECTIONS = ("dependencies", "devDependencies", "optionalDependencies")
UNPINNED_SPEC = re.compile(r"^(?:\*|latest|https?://|git\+|git://)", re.I)
REQ_FILE_RE = re.compile(r"(?:^|/)requirements[^/]*\.txt$|(^|/)pyproject\.toml$")


def check_pkg_json(folder, root, head, rel):
    base_raw = fg.git(folder, "show", f"{root}:{rel}")
    head_raw = fg.git(folder, "show", f"{head}:{rel}")
    if head_raw is None:
        return [], []
    try:
        base_doc = json.loads(base_raw.decode("utf-8")) if base_raw is not None else {}
        head_doc = json.loads(head_raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise Blocked(f"invalid JSON in {rel}: {exc}")

    added, bad_specs = [], []
    for sec in DEP_SECTIONS:
        old_deps = base_doc.get(sec) or {}
        new_deps = head_doc.get(sec) or {}
        if not isinstance(old_deps, dict) or not isinstance(new_deps, dict):
            continue
        for pkg, spec in sorted(new_deps.items()):
            if pkg not in old_deps:
                added.append((rel, sec, pkg, str(spec)))
            if old_deps.get(pkg) != spec and UNPINNED_SPEC.match(str(spec).strip()):
                bad_specs.append((rel, sec, pkg, str(spec)))
    return added, bad_specs


def check_py_manifest(folder, root, head, rel):
    diff_raw = fg.git(folder, "diff", "-U0", "--no-ext-diff", "--no-textconv",
                      root, head, "--", rel)
    if diff_raw is None:
        return [], []
    added, bad_specs = [], []
    for line in diff_raw.decode("utf-8", "replace").splitlines():
        if not line.startswith("+") or line.startswith("+++"):
            continue
        val = line[1:].strip()
        if not val or val.startswith(("#", "[", "-")):
            continue
        if rel.endswith("pyproject.toml") and "=" in val and not any(op in val for op in ("==", ">=", "<=", "~=")):
            continue
        pkg = re.split(r"[=<>!~\s;]", val, maxsplit=1)[0].strip('"\' ')
        if pkg:
            added.append((rel, "python", pkg, val))
        if re.search(r"https?://|git\+", val, re.I):
            bad_specs.append((rel, "python", pkg or val, val))
    return added, bad_specs


def run_check(a, out):
    if not fg.SHA.fullmatch(a.head):
        raise Refused(f"--head must be 40-hex commit id: {a.head!r}")
    folder = fg.repo_dir_of(a.repo_dir)
    base_sha = fg.resolve_base(folder, a.base)
    if not fg.has_commit(folder, a.head):
        raise Blocked(f"cannot read commit {a.head[:12]}")
    root = fg.merge_base(folder, base_sha, a.head)
    if not root:
        raise Blocked(f"no merge base for {a.head[:12]} and {a.base}")

    files = fg.changed_files(folder, base_sha, a.head)
    added, bad_specs = [], []
    for rel in files:
        if pathlib.PurePosixPath(rel).name == "package.json":
            a_items, b_items = check_pkg_json(folder, root, a.head, rel)
            added.extend(a_items)
            bad_specs.extend(b_items)
        elif REQ_FILE_RE.search(rel):
            a_items, b_items = check_py_manifest(folder, root, a.head, rel)
            added.extend(a_items)
            bad_specs.extend(b_items)

    for rel, sec, pkg, spec in added:
        print(f"dep-check: ADDED {rel} [{sec}] {pkg}={spec}", file=out)
    for rel, sec, pkg, spec in bad_specs:
        print(f"dep-check: BAD SPEC {rel} [{sec}] {pkg}={spec}", file=out)

    if bad_specs:
        print(f"dep-check: REFUSED {len(bad_specs)} unpinned or URL dependency spec(s)", file=out)
        out.flush()
        return 1
    if added and a.tier in ("T0", "T1"):
        print(f"dep-check: REFUSED {len(added)} new dependency(s) on {a.tier}; requires at least T2",
              file=out)
        out.flush()
        return 1
    print(f"dep-check: PASS ({len(added)} added)", file=out)
    out.flush()
    return 0


def parser():
    p = argparse.ArgumentParser(description="Gate new dependencies by tier and spec pinning.")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--repo-dir", required=True)
    c.add_argument("--base", required=True)
    c.add_argument("--head", required=True)
    c.add_argument("--tier", required=True, choices=fg.TIERS)
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        return run_check(a, out)
    except Refused as exc:
        print(f"dep-check: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"dep-check: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"dep-check: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
