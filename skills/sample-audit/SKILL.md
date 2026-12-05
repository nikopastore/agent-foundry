---
name: sample-audit
description: Post-merge quality taste-test of auto-merged commits to catch shortcuts, tautological tests, or god-file growth and fix the environment rather than individual PRs.
---
# Sample audit

Read-only audit of landed work. Never edit `main` directly or fix one-off style nits.

1. **[script] Sample:** run `python3 scripts/sample_commits.py --repo-dir <repo> --days 7
   --count 5 --json`. Exit 2 = BLOCKED; stop and report.
2. **Inspect diffs:** run `git show <sha>` on each sampled commit (largest churn + random picks).
   Check for shortcuts, tautological tests, copied helpers, or growing god files.
3. **Look for patterns:** separate isolated glitches from recurring shortcuts (`>= 2` commits
   or an unguarded failure mode).
4. **Harden the environment:** map each systemic finding to the highest constraint layer
   (`type > lint/check > folder convention > deterministic CLI/codemod > skill prose`), log via
   `scripts/garden.py add` or `scripts/friction.py add`, and file one T1 `/intake` ticket.
5. **Report:** sampled SHAs, quality verdict, and the single highest-leverage environment fix.
