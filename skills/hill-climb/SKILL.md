---
name: hill-climb
description: Bounded metric-driven optimization loop for two-way T1/T2 performance, bundle, or speed targets using an immutable benchmark and verify command.
---
# Hill climb

Use only on **two-way-door T1/T2** optimization work (never T3, money, auth, or migrations).

1. **Setup:** claim scope in a fresh worktree (`skills/feature/claim.md`), pin an immutable
   `verify` command and numeric `benchmark` command, and set caps (default: 10 rounds, 3
   non-improving rounds stop, wall-clock limit). Never edit grading machinery (core rule 5).
2. **[script] Baseline:** run `verify` and median-of-3 `benchmark`; record the baseline in
   `scripts/run_log.py add --ticket <id> --step baseline --result PASS`.
3. **Iterate (one hypothesis per round):** edit inside claimed scope, run `verify`, then run
   median-of-3 `benchmark`.
   - Strictly better metric + `verify` PASS: commit round, log `PASS` with metric to `run_log.py`.
   - Equal/worse metric or `verify` FAIL: discard round edits cleanly, log `FAIL` to `run_log.py`.
4. **Stop** when target is met, 3 consecutive rounds fail to improve, or round/time cap hits.
5. **Ship:** run `/no-comments`, `/review-pr` (with `tests` + `performance` lenses), and
   `scripts/ship_pr.py`. Report baseline, final metric, delta, and kept vs. discarded rounds.
