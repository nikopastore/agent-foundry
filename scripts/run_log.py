#!/usr/bin/env python3
"""run-log: append-only TSV audit trail for unattended ticket runs (schemas/run-log.md).

  run_log.py add --ticket ID --step S --decision TEXT [--command CMD]
                 --result PASS|FAIL|BLOCKED|INFO|SKIP [--at UTC]
  run_log.py summary --ticket ID [--last N]

Exit 0 done. Exit 1 REFUSED (bad input). Exit 2 BLOCKED (overlay/IO error).
"""
import argparse
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import claim  # noqa: E402
import secrets_guard as sg  # noqa: E402
from claim import Blocked, Refused  # noqa: E402

HEADER = "timestamp\tticket\tstep\tdecision\tcommand\tresult\n"
RESULTS = ("PASS", "FAIL", "BLOCKED", "INFO", "SKIP")
STEP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,63}$")


def runs_dir():
    overlay = os.environ.get("FOUNDRY_OVERLAY")
    if not overlay:
        raise Blocked("FOUNDRY_OVERLAY is not set")
    folder = pathlib.Path(overlay) / "state" / "runs"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise Blocked(f"cannot create runs dir {folder}: {exc}")
    return folder


def clean_cell(text, label, allow_empty=False):
    val = re.sub(r"[\t\r\n]+", " ", text).strip()
    if not val and not allow_empty:
        raise Refused(f"{label} cannot be empty")
    return val or "-"


def run_file(ticket):
    if not claim.TICKET.match(ticket):
        raise Refused(f"invalid ticket id: {ticket!r}")
    return runs_dir() / f"{ticket}.tsv"


def cmd_add(a, out):
    if not STEP_RE.match(a.step):
        raise Refused(f"invalid step {a.step!r}")
    if a.at:
        try:
            claim.parse_stamp(a.at)
            at = a.at
        except ValueError:
            raise Refused(f"at must be UTC YYYY-MM-DDTHH:MM:SSZ: {a.at!r}")
    else:
        at = claim.stamp(claim.now())
    decision = sg.redact(clean_cell(a.decision, "decision"))
    command = sg.redact(clean_cell(a.command or "-", "command", allow_empty=True))
    path = run_file(a.ticket)
    line = f"{at}\t{a.ticket}\t{a.step}\t{decision}\t{command}\t{a.result}\n"
    with claim.Lock(path.parent, name=f".{a.ticket}.lock", label="run log lock"):
        try:
            need_header = not path.exists() or path.stat().st_size == 0
            with open(path, "a", encoding="utf-8") as fh:
                if need_header:
                    fh.write(HEADER)
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as exc:
            raise Blocked(f"cannot write {path}: {exc}")
    print(f"run-log: added {a.ticket} {a.step} {a.result}", file=out)
    out.flush()
    return 0


def cmd_summary(a, out):
    path = run_file(a.ticket)
    if not path.exists():
        raise Blocked(f"no run log for {a.ticket}: {path}")
    try:
        lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    except OSError as exc:
        raise Blocked(f"cannot read {path}: {exc}")
    if not lines or lines[0] != HEADER.strip():
        raise Blocked(f"invalid TSV header in {path}")
    rows = []
    for n, raw in enumerate(lines[1:], 2):
        parts = raw.split("\t")
        if len(parts) != 6 or parts[5] not in RESULTS:
            raise Blocked(f"corrupt row line {n} in {path}")
        rows.append(parts)
    counts = {r: sum(1 for row in rows if row[5] == r) for r in RESULTS}
    counts_text = ", ".join(f"{k}={v}" for k, v in counts.items() if v)
    print(f"run-log: {a.ticket}: {len(rows)} steps ({counts_text or 'empty'})", file=out)
    for ts, _, step, decision, cmd, res in rows[-a.last:]:
        print(f"- [{ts}] {step} [{res}]: {decision} (`{cmd}`)", file=out)
    out.flush()
    return 0


def parser():
    p = argparse.ArgumentParser(description="Append-only TSV run log per ticket.")
    sub = p.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("--ticket", required=True)
    add.add_argument("--step", required=True)
    add.add_argument("--decision", required=True)
    add.add_argument("--command", default="-")
    add.add_argument("--result", required=True, choices=RESULTS)
    add.add_argument("--at")
    s = sub.add_parser("summary")
    s.add_argument("--ticket", required=True)
    s.add_argument("--last", type=int, default=10)
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        return cmd_add(a, out) if a.cmd == "add" else cmd_summary(a, out)
    except Refused as exc:
        print(f"run-log: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"run-log: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"run-log: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
