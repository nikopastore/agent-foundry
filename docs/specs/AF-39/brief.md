# Change brief: AF-39

## Outcome
Maintainers can compare models and variants on calibrated tasks, check which commit a user journey exercised, and see whether a reported problem returned after a fix.

## Non-goals
No changes to approvals, merge gates, deployment or automatic model selection.

## What changes from today
Golden reports currently summarize pass@1. Add independent calibration and separate candidate results by model and variant. Add journey receipts, extend garden clusters with evidence of recurrence, and expand the four installer targets to six.

## Reversibility
T2, two-way door. Remove new skill links with the installer before reverting. Existing records remain usable without the added fields.

## Rollout & Health Check
No feature flag. Run the four synthetic cases in `scripts/test_evidence.py` in isolation. Expect `python3 scripts/verify.py` to print `verify: passed (4 of 4 checks passed)`.

## Picture (T2)
| Input | What the maintainer sees |
|---|---|
| Base fails and reference passes the pinned check | Candidate scores by model and variant |
| Journey run | Receipt for the tested commit |
| Repeated finding | Source, replacement and recurrence |
| Installer | Existing targets plus Hermes and OpenCode |

## Decisions already made
Pin the independent check so candidates cannot redefine success. Keep journey receipts report-only so they cannot authorize a merge.

## Interfaces that must not change
Preserve existing installer targets, user-owned files, garden history and approval rules.

## Unknowns
No open decisions in scope.

## Acceptance criteria
| # | Criterion | Test id |
|---|---|---|
| 1 | Require a failing base and passing reference under the same pinned independent check. Exclude invalid calibration from calibrated results and separate candidate metrics by model and variant. | `test_calibration` |
| 2 | Show a journey receipt only as evidence for its exact commit. A different commit cannot inherit the result. | `test_journey` |
| 3 | Record a finding's source and replacement and distinguish a recurrence after replacement from earlier observations. | `test_garden` |
| 4 | Install Hermes and OpenCode alongside the four existing targets and preserve user-owned files. | `test_install` |

## Plan (T2)
1. Exercise base, reference and candidate revisions in a disposable repository with `test_calibration`.
2. Record a journey and compare two commit IDs in `test_journey`.
3. Replay findings before and after a replacement in `test_garden`.
4. Exercise the installer in temporary destinations with `test_install`. Run repository verification and a separate end-to-end check.

## Execution details

- Pin the checker by SHA-256 plus a full reference Git revision for its fixtures. Recheck both controls for every score. Require a named assertion failure, then nonzero passing coverage.
- Record a clean HEAD before and after the journey command and compare the receipt to an independent plan, including scenario and the digest of the receipt itself. The verifier reports separate artifact paths alongside the receipt. An unavailable receipt only affects reporting.
- Use repo and correction ID in UTC event order, breaking ties by append order. A fixed event starts a new window. Leave older unkeyed rows in the original clusters.
- Link under ~/.hermes/skills and ~/.config/opencode/skills. Preserve the existing four roots and external links.
- Separate CLI smoke in a disposable overlay: run python3 scripts/calibrate.py report after replay (expect calibrated controls), python3 scripts/journey.py check with a matching plan (expect PASS), and python3 scripts/garden.py list --json (expect one recurrence after fix).
