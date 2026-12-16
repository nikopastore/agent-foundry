#!/usr/bin/env python3
"""garden: buffer and cluster codebase anti-patterns before fixing (schemas/garden.md).

  garden.py add --repo OWNER/NAME --pattern PAT --path PATH --summary TEXT
                --constraint type|lint|convention|codemod|test|prose [--ticket ID] [--at UTC]
  garden.py list [--repo OWNER/NAME] [--pattern PAT] [--min-count N] [--json]

Exit 0 done. Exit 1 REFUSED. Exit 2 BLOCKED.
"""
import argparse
import collections
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import claim  # noqa: E402
import secrets_guard as sg  # noqa: E402
from claim import Blocked, Refused  # noqa: E402

PATTERNS = ("god-file", "footgun", "duplication", "dead-code", "unsafe-cast", "boundary-leak", "other")
CONSTRAINTS = ("type", "lint", "convention", "codemod", "test", "prose")


def garden_path():
    overlay = os.environ.get("FOUNDRY_OVERLAY")
    if not overlay:
        raise Blocked("FOUNDRY_OVERLAY is not set")
    folder = pathlib.Path(overlay) / "state"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise Blocked(f"cannot create state folder {folder}: {exc}")
    return folder / "garden.jsonl"


def read_all(path):
    rows = []
    if not path.exists():
        return rows
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise Blocked(f"cannot read {path}: {exc}")
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if (not isinstance(row, dict) or row.get("pattern") not in PATTERNS
                    or row.get("constraint") not in CONSTRAINTS):
                raise ValueError("invalid garden record")
            row["_repo"] = claim.norm_repo(str(row["repo"]))
        except (ValueError, KeyError, TypeError, Refused) as exc:
            raise Blocked(f"corrupt garden line {n} in {path}: {exc}")
        rows.append(row)
    return rows


def example_path(value):
    if value is None:
        return ""
    value = value.strip()
    if pathlib.PureWindowsPath(value).drive or value.startswith("~") or ":" in value:
        raise Refused("use a repository-relative example path")
    try:
        return sg.redact(claim.norm_path(value))
    except Refused:
        raise Refused("use a repository-relative example path") from None


def cmd_add(a, out):
    repo = claim.norm_repo(a.repo)
    path_val = claim.norm_path(a.path) if "*" not in a.path and "?" not in a.path else a.path.strip()
    summary = sg.redact(" ".join(a.summary.split()))
    if not summary:
        raise Refused("--summary must not be empty")
    if a.ticket is not None and not claim.TICKET.match(a.ticket):
        raise Refused(f"invalid ticket id: {a.ticket!r}")
    if a.at:
        try:
            claim.parse_stamp(a.at)
            at = a.at
        except ValueError:
            raise Refused(f"at must be UTC YYYY-MM-DDTHH:MM:SSZ: {a.at!r}")
    else:
        at = claim.stamp(claim.now())
    row = {"at": at, "repo": repo, "pattern": a.pattern, "path": path_val,
           "summary": summary, "constraint": a.constraint, "ticket": a.ticket}
    if a.correction:
        if not claim.TICKET.fullmatch(a.correction) or (a.event == "fixed" and not (a.replacement or "").strip()):
            raise Refused("need a correction ID and a replacement for each fix")
        row.update(correction=a.correction, event=a.event,
                   source=example_path(a.source), basis=a.basis,
                   replacement=example_path(a.replacement))
    elif a.event != "seen" or a.source or a.replacement or a.basis != "hypothesis":
        raise Refused("need --correction")
    gp = garden_path()
    with claim.Lock(gp.parent, name=".garden.lock", label="garden lock"):
        if a.correction and any(r["_repo"] == repo and r.get("correction") == a.correction
                                and r["pattern"] != a.pattern for r in read_all(gp)):
            raise Refused("keep one pattern per correction")
        try:
            with open(gp, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=True) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as exc:
            raise Blocked(f"cannot write {gp}: {exc}")
    print(f"garden: logged {a.pattern}->{a.constraint} {repo} {path_val}", file=out)
    out.flush()
    return 0


def cmd_list(a, out):
    if a.min_count < 1:
        raise Refused("--min-count must be >= 1")
    gp = garden_path()
    with claim.Lock(gp.parent, name=".garden.lock", label="garden lock"):
        rows = read_all(gp)
    if a.repo:
        want = claim.norm_repo(a.repo)
        rows = [r for r in rows if r["_repo"] == want]
    if a.pattern:
        rows = [r for r in rows if r["pattern"] == a.pattern]
    windows = {}
    events = [r for r in rows if r.get("correction")]
    for r in sorted(events, key=lambda event: claim.parse_stamp(event["at"])):
        key = r["_repo"], r["correction"]
        window = windows.setdefault(key, dict(repo=key[0], correction=key[1], source=None,
                                               replacement=None, opportunities=0, recurrences=0))
        if r.get("source") and not window["source"]:
            window["source"] = r["source"]
        if r["event"] == "fixed":
            window.update(replacement=r["replacement"], opportunities=0, recurrences=0)
        elif window["replacement"]:
            window["opportunities"] += 1
            window["recurrences"] += int(r["event"] == "seen")
    findings = [r for r in rows if r.get("event", "seen") == "seen"]
    grouped = collections.Counter((r["_repo"], r["pattern"], r["constraint"]) for r in findings)
    paths_by_key = collections.defaultdict(set)
    for r in findings:
        paths_by_key[(r["_repo"], r["pattern"], r["constraint"])].add(r["path"])
    clusters = [
        {"repo": r, "pattern": p, "constraint": c, "count": n, "paths": sorted(paths_by_key[(r, p, c)])}
        for (r, p, c), n in grouped.most_common() if n >= a.min_count
    ]
    if a.json:
        clean_rows = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]
        print(json.dumps({"total": len(clean_rows), "findings": len(findings), "clusters": clusters, "items": clean_rows, "corrections": list(windows.values())}, indent=2),
              file=out)
        out.flush()
        return 0
    print(f"garden: {len(findings)} findings, {len(clusters)} cluster(s) with count>={a.min_count}", file=out)
    for w in windows.values():
        if w["replacement"]:
            print(f"- {w['repo']} {w['correction']}: {w['recurrences']}/{w['opportunities']} after fix", file=out)
    for cl in clusters:
        print(f"- {cl['count']}x [{cl['pattern']} -> {cl['constraint']}] {cl['repo']} "
              f"({', '.join(cl['paths'][:4])})", file=out)
    out.flush()
    return 0


def parser():
    p = argparse.ArgumentParser(description="Buffer and cluster codebase anti-patterns.")
    sub = p.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("--repo", required=True)
    add.add_argument("--pattern", required=True, choices=PATTERNS)
    add.add_argument("--path", required=True)
    add.add_argument("--summary", required=True)
    add.add_argument("--constraint", required=True, choices=CONSTRAINTS)
    add.add_argument("--ticket")
    add.add_argument("--at")
    add.add_argument("--correction")
    add.add_argument("--event", choices=("seen", "fixed", "clean"), default="seen")
    add.add_argument("--source")
    add.add_argument("--basis", choices=("hypothesis", "observed"), default="hypothesis")
    add.add_argument("--replacement")
    ls = sub.add_parser("list")
    ls.add_argument("--repo")
    ls.add_argument("--pattern", choices=PATTERNS)
    ls.add_argument("--min-count", type=int, default=1)
    ls.add_argument("--json", action="store_true")
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        return cmd_add(a, out) if a.cmd == "add" else cmd_list(a, out)
    except Refused as exc:
        print(f"garden: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"garden: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"garden: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
