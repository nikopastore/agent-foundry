#!/usr/bin/env python3
"""friction: append and group agent friction items (schemas/friction.md).

  friction.py add --repo OWNER/NAME --category type|test|doc|tool|flaky|env
                  --path PATH --summary TEXT --repro TEXT [--ticket ID] [--at UTC]
  friction.py list [--repo OWNER/NAME] [--category CAT] [--json]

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
from claim import Blocked, Refused  # noqa: E402

CATEGORIES = ("type", "test", "doc", "tool", "flaky", "env")


def friction_path():
    overlay = os.environ.get("FOUNDRY_OVERLAY")
    if not overlay:
        raise Blocked("FOUNDRY_OVERLAY is not set")
    folder = pathlib.Path(overlay) / "state"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise Blocked(f"cannot create state folder {folder}: {exc}")
    return folder / "friction.jsonl"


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
            if not isinstance(row, dict) or row.get("category") not in CATEGORIES:
                raise ValueError("invalid friction record")
            row["_repo"] = claim.norm_repo(str(row["repo"]))
        except (ValueError, KeyError, TypeError, Refused) as exc:
            raise Blocked(f"corrupt friction line {n} in {path}: {exc}")
        rows.append(row)
    return rows


def cmd_add(a, out):
    repo = claim.norm_repo(a.repo)
    path_val = claim.norm_path(a.path) if "*" not in a.path and "?" not in a.path else a.path.strip()
    summary = " ".join(a.summary.split())
    repro = " ".join(a.repro.split())
    if not summary or not repro:
        raise Refused("--summary and --repro must not be empty")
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
    row = {"at": at, "repo": repo, "category": a.category, "path": path_val,
           "summary": summary, "repro": repro, "ticket": a.ticket}
    fp = friction_path()
    with claim.Lock(fp.parent, name=".friction.lock", label="friction lock"):
        try:
            with open(fp, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=True) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as exc:
            raise Blocked(f"cannot write {fp}: {exc}")
    print(f"friction: logged {a.category} {repo} {path_val}", file=out)
    out.flush()
    return 0


def cmd_list(a, out):
    fp = friction_path()
    rows = read_all(fp)
    if a.repo:
        want = claim.norm_repo(a.repo)
        rows = [r for r in rows if r["_repo"] == want]
    if a.category:
        rows = [r for r in rows if r["category"] == a.category]
    grouped = collections.Counter((r["_repo"], r["path"], r["category"]) for r in rows)
    clusters = [{"repo": r, "path": p, "category": c, "count": n}
                for (r, p, c), n in grouped.most_common()]
    if a.json:
        clean_rows = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]
        print(json.dumps({"total": len(clean_rows), "clusters": clusters, "items": clean_rows}, indent=2),
              file=out)
        out.flush()
        return 0
    print(f"friction: {len(rows)} items across {len(clusters)} hotspots", file=out)
    for cl in clusters:
        print(f"- {cl['count']}x [{cl['category']}] {cl['repo']} {cl['path']}", file=out)
    out.flush()
    return 0


def parser():
    p = argparse.ArgumentParser(description="Log and cluster agent friction.")
    sub = p.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("--repo", required=True)
    add.add_argument("--category", required=True, choices=CATEGORIES)
    add.add_argument("--path", required=True)
    add.add_argument("--summary", required=True)
    add.add_argument("--repro", required=True)
    add.add_argument("--ticket")
    add.add_argument("--at")
    ls = sub.add_parser("list")
    ls.add_argument("--repo")
    ls.add_argument("--category", choices=CATEGORIES)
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
        print(f"friction: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"friction: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"friction: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
