---
name: weekly-factory-review
description: Run a weekly 15-minute factory health review across metrics, agent friction, golden evals, and harness pruning.
---
# Weekly factory review

Read-only review plus T1 intake tickets. Run once a week with `FOUNDRY_OVERLAY` set.

1. **[script] Scoreboard:** run `python3 scripts/metrics.py --days 7` (and `--json` if archiving).
   Record round-1 approval rate, mean rounds by tier, and top `--mistake` codes.
2. **[script] Friction & transcripts:** run `python3 scripts/friction.py list`, `/transcript-mine`,
   and `/friction-sweep` to turn recurring clusters (`count >= 2`) into one T1 `/intake` ticket.
3. **[script] Garden clusters:** run `python3 scripts/garden.py list --min-count 2` (`/garden`)
   to turn buffered codebase anti-patterns into one lint rule, convention, or T1 ticket.
4. **Sample audit:** run `/sample-audit` (`scripts/sample_commits.py --days 7 --count 5`) on
   auto-merged PRs to catch shortcuts or tautological tests CI missed.
5. **[script] Golden evals:** run `python3 scripts/eval_golden.py report` and `check` to confirm
   `pass@1` is not drifting and no manifest broke.
6. **Harness check:** if a model family changed or rules piled up around one failure mode,
   schedule `/harness-audit` to prune obsolete rules or workarounds.
7. **Decide one change:** pick the single highest-leverage fix using the constraint hierarchy
   (`type > lint/check > folder convention > deterministic CLI/codemod > skill prose`).
8. **Report:** 6-line summary: scoreboard delta, top mistake, friction/garden clusters, sample
   audit verdict, golden status, and the one recommended fix.

Compare `python3 scripts/calibrate.py report` with the manifest inventory. Distinguish
calibrated controls from actual candidate trials. Review garden recurrence counts after each
fix. Zero opportunities or zero model trials means no evidence.
