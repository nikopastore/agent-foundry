---
name: friction-sweep
description: Cluster logged agent friction items and file T1 cleanup tickets so the codebase self-heals over time. Run weekly or nightly.
---
# Friction sweep

Turns recurring agent papercuts into small T1 fixes. Read-only until filing tickets via `/intake`.

1. **[script] Gather hotspots:** run `python3 scripts/friction.py list --json` and optionally
   include `/transcript-mine` clusters. If exit 2 (BLOCKED), stop and report.
2. **Cluster:** group items sharing the same root cause (lying type, flaky test, broken CLI,
   stale doc). Prioritize hotspots with `count >= 2` or items blocking T2/T3 runs.
3. **Inspect code:** confirm each hotspot is still real in `origin/main` before opening work.
4. **File T1 tickets:** run `/intake` for each verified cluster (keep each ticket under one PR)
   and target the highest constraint layer:
   `type > lint/check > folder convention > deterministic CLI/codemod > skill prose`.
   Record the new ticket id when filing follow-ups.
5. **Propose kit changes:** if a cluster came from a missing kit check or rule, add one line
   to the report for the owner.
6. **Report:** hotspots found, tickets opened (with ids), and items already resolved on `main`.
