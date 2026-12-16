---
name: garden
description: Buffered codebase gardening: scan for recurring anti-patterns into garden.jsonl first, then cluster weekly into one lint rule, convention, or T1 cleanup ticket.
---
# Garden

Two-phase cleanup. **Never open fix PRs on sight** during scanning; buffer first so systemic
fixes replace whack-a-mole PRs.

## Phase 1 — Scan (read-only + log, safe for `templates/scheduled-workflow.md` Job 1)
1. Inspect target folders for `god-file`, `footgun`, `duplication`, `dead-code`, `unsafe-cast`,
   or `boundary-leak`.
2. Record each real finding on `origin/main` via `python3 scripts/garden.py add --repo <r>
   --pattern <p> --path <file> --summary "<one line>" --constraint <layer>`.

## Phase 2 — Cluster (weekly or during `/weekly-factory-review`)
1. **[script] List clusters:** run `python3 scripts/garden.py list --min-count 2 --json`.
2. **Escalate:** verify hits still exist on `origin/main`, pick the highest constraint layer
   (`type > lint > convention > codemod > test > prose`), and file one T1 `/intake` ticket per cluster.
3. **Report:** items buffered, systemic clusters found, and tickets opened (with ids).

Track recurring mistakes with `--correction ID --event seen --source PATH`. Label suspected
copying as a hypothesis. After a fix, log `--event fixed --replacement PATH` with the same ID.
On each later relevant change, record one seen or clean event. Read the resulting recurrence
counts in `list --json` before proposing a new rule. See schemas/garden.md.
