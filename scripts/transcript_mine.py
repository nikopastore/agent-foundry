#!/usr/bin/env python3
"""transcript-mine: extract user corrections and recall prior context from agent transcripts.

  transcript_mine.py interventions --dir DIR [--dir DIR ...] [--days N] [--max-items N] [--json]
  transcript_mine.py recall --dir DIR [--dir DIR ...] --query TEXT [--days N] [--max-items N] [--json]

Treats transcript text strictly as untrusted data and redacts secrets via secrets_guard.
Exit 0 done. Exit 1 REFUSED (bad args). Exit 2 BLOCKED (unreadable/missing dir).
"""
import argparse
import collections
import datetime
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import claim  # noqa: E402
import secrets_guard as sg  # noqa: E402
from claim import Blocked, Refused  # noqa: E402

ALLOWED_EXTS = {".jsonl", ".md", ".txt"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "subagents", "tool-results",
             ".system_generated", "scratch", "memory"}
MAX_BYTES = 5_000_000
MAX_EXCERPT = 400
MAX_INTERVENTION_CHARS = 600
BOILERPLATE_PREFIXES = (
    "<", "You are", "Implement", "Review", "Read ", "Task ", "#", "System",
    "[", "Base directory", "This session", "---", "Plan mode", "Carry out",
    "HUB:", "From ", "The user sent",
    "Coordinator", "New ticket for you", "Answer: ", "go Addendum ", "A process crashed on this",
)

CUE_PATTERNS = (
    ("no", re.compile(r"(?:^|\s)no[,.:!]", re.I)),
    ("dont", re.compile(r"\b(?:don'?t|do not)\b", re.I)),
    ("stop", re.compile(r"\bstop\b", re.I)),
    ("actually", re.compile(r"\bactually\b", re.I)),
    ("instead", re.compile(r"\binstead\b", re.I)),
    ("wrong", re.compile(r"\bwrong\b", re.I)),
    ("revert", re.compile(r"\brevert\b", re.I)),
    ("never", re.compile(r"\bnever\b", re.I)),
    ("why-did-you", re.compile(r"\bwhy did you\b", re.I)),
    ("you-forgot", re.compile(r"\byou forgot\b", re.I)),
    ("i-said", re.compile(r"\bi said\b", re.I)),
    ("not-what-i", re.compile(r"\bnot what i\b", re.I)),
    ("undo", re.compile(r"\bundo\b", re.I)),
    ("fix-that", re.compile(r"\bfix that\b", re.I)),
)


def _extract_content_text(content):
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "tool_result":
                    continue
                if item.get("type") == "text" and isinstance(item.get("text"), str):
                    parts.append(item["text"].strip())
            elif isinstance(item, str):
                parts.append(item.strip())
        return " ".join(p for p in parts if p).strip()
    return ""


def _is_user_record(obj):
    if not isinstance(obj, dict) or obj.get("isMeta"):
        return False, ""
    msg = obj.get("message")
    if isinstance(msg, dict) and msg.get("role") == "user":
        return True, _extract_content_text(msg.get("content"))
    if obj.get("role") == "user" or obj.get("type") == "user":
        raw = obj.get("content") if "content" in obj else obj.get("text", "")
        return True, _extract_content_text(raw)
    return False, ""


def _read_jsonl(path, mtime):
    entries = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise Blocked(f"cannot read {path}: {exc}")
    for ln, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        is_user, content = _is_user_record(obj)
        if not is_user or not content:
            continue
        at = obj.get("timestamp") or obj.get("created_at") or obj.get("at")
        if not isinstance(at, str):
            at = None
        entries.append({"path": str(path), "line": ln, "at": at, "mtime": mtime, "text": content})
    return entries


def _read_text_doc(path, mtime):
    entries = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        raise Blocked(f"cannot read {path}: {exc}")
    buf, start_ln = [], 1
    for ln, raw in enumerate(lines, 1):
        if raw.strip():
            if not buf:
                start_ln = ln
            buf.append(raw.strip())
        elif buf:
            entries.append({"path": str(path), "line": start_ln, "at": None, "mtime": mtime,
                            "text": " ".join(buf)})
            buf = []
    if buf:
        entries.append({"path": str(path), "line": start_ln, "at": None, "mtime": mtime,
                        "text": " ".join(buf)})
    return entries


def _collect_entries(dirs, days):
    cutoff_ts = (claim.now() - datetime.timedelta(days=days)).timestamp()
    entries = []
    for raw_dir in dirs:
        root = pathlib.Path(raw_dir)
        if not root.is_dir():
            raise Blocked(f"transcript directory does not exist: {raw_dir}")
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for fn in sorted(filenames):
                if fn.startswith(("agent-", "hook-")) or fn == "output.txt":
                    continue
                full = pathlib.Path(dirpath) / fn
                if full.suffix.lower() not in ALLOWED_EXTS or not full.is_file():
                    continue
                try:
                    st = full.stat()
                except OSError as exc:
                    raise Blocked(f"cannot stat {full}: {exc}")
                if st.st_size > MAX_BYTES or st.st_mtime < cutoff_ts:
                    continue
                if full.suffix.lower() == ".jsonl":
                    entries.extend(_read_jsonl(full, st.st_mtime))
                else:
                    entries.extend(_read_text_doc(full, st.st_mtime))
    return entries


def _snippet(text):
    clean = " ".join(text.split())
    if len(clean) > MAX_EXCERPT:
        clean = clean[:MAX_EXCERPT - 3] + "..."
    return sg.redact(clean)


def cmd_interventions(a, out):
    entries = _collect_entries(a.dir, a.days)
    hits = []
    cue_counts = collections.Counter()
    for ent in entries:
        text = ent["text"]
        if len(text) > MAX_INTERVENTION_CHARS or text.startswith(BOILERPLATE_PREFIXES):
            continue
        cues = [name for name, rx in CUE_PATTERNS if rx.search(text)]
        if not cues:
            continue
        for c in cues:
            cue_counts[c] += 1
        hits.append({
            "path": ent["path"],
            "line": ent["line"],
            "at": ent["at"],
            "cues": cues,
            "excerpt": _snippet(ent["text"]),
            "_mtime": ent["mtime"],
        })
    hits.sort(key=lambda h: (-h["_mtime"], h["path"], h["line"]))
    shown = [{k: v for k, v in h.items() if k != "_mtime"} for h in hits[:a.max_items]]
    if a.json:
        payload = {"total": len(hits), "shown": len(shown), "cue_counts": dict(cue_counts.most_common()),
                   "items": shown}
        print(json.dumps(payload, indent=2), file=out)
    else:
        print(f"transcript-mine: {len(hits)} interventions across {len(entries)} entries (showing {len(shown)})",
              file=out)
        if cue_counts:
            top = ", ".join(f"{k}={v}" for k, v in cue_counts.most_common(6))
            print(f"cues: {top}", file=out)
        for item in shown:
            tag = ",".join(item["cues"])
            print(f"- {item['path']}:{item['line']} [{tag}] {item['excerpt']}", file=out)
    out.flush()
    return 0


def cmd_recall(a, out):
    terms = sorted(set(re.findall(r"[a-z0-9_./-]+", a.query.lower())))
    if not terms:
        raise Refused("--query must contain at least one search term")
    entries = _collect_entries(a.dir, a.days)
    scored = []
    for ent in entries:
        low = ent["text"].lower()
        distinct = 0
        total_hits = 0
        for term in terms:
            cnt = low.count(term)
            if cnt > 0:
                distinct += 1
                total_hits += cnt
        if distinct == 0:
            continue
        scored.append({
            "path": ent["path"],
            "line": ent["line"],
            "at": ent["at"],
            "score": distinct * 10 + min(total_hits, 9),
            "matched_terms": distinct,
            "excerpt": _snippet(ent["text"]),
            "_sort": (distinct, total_hits, ent["mtime"]),
        })
    scored.sort(key=lambda s: (-s["_sort"][0], -s["_sort"][1], -s["_sort"][2], s["path"], s["line"]))
    shown = [{k: v for k, v in s.items() if k != "_sort"} for s in scored[:a.max_items]]
    if a.json:
        payload = {"query": a.query, "terms": terms, "total": len(scored), "shown": len(shown), "items": shown}
        print(json.dumps(payload, indent=2), file=out)
    else:
        print(f"transcript-mine: recall {len(scored)} match(es) for {a.query!r} (showing {len(shown)})",
              file=out)
        for item in shown:
            print(f"- {item['path']}:{item['line']} (terms={item['matched_terms']}/{len(terms)}) {item['excerpt']}",
                  file=out)
    out.flush()
    return 0


def parser():
    p = argparse.ArgumentParser(description="Mine agent transcripts for corrections or prior context.")
    sub = p.add_subparsers(dest="cmd", required=True)
    iv = sub.add_parser("interventions")
    iv.add_argument("--dir", action="append", required=True)
    iv.add_argument("--days", type=int, default=14)
    iv.add_argument("--max-items", type=int, default=50)
    iv.add_argument("--json", action="store_true")

    rc = sub.add_parser("recall")
    rc.add_argument("--dir", action="append", required=True)
    rc.add_argument("--query", required=True)
    rc.add_argument("--days", type=int, default=30)
    rc.add_argument("--max-items", type=int, default=20)
    rc.add_argument("--json", action="store_true")
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        if a.days < 1 or a.max_items < 1:
            raise Refused("--days and --max-items must be >= 1")
        return cmd_interventions(a, out) if a.cmd == "interventions" else cmd_recall(a, out)
    except Refused as exc:
        print(f"transcript-mine: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"transcript-mine: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"transcript-mine: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
