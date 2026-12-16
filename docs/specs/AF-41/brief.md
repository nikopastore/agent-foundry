# AF-41 change brief

## Outcome
A coordinator can track scoped ticket work while disconnected and reconcile it on reconnect. Offline records never grant authority.

## Non-goals
No scheduler, live claim acquisition, approval, merge, policy change or automatic resolution of disputes.

## What changes from today
The gate checks live claims for overlap. Add `scripts/offline.py` to initialize an isolated, time-limited overlay from a trusted snapshot, queue work, show status and sync to a local or SSH destination. The claim command limits new leases and renewals when outage.json is present. The coordinator invokes sync on reconnect. The command checks for conflicts and stages records automatically.

## Reversibility
T2, two-way door. Stop invoking the CLI and revert the addition. Existing state needs no migration. Retain pending records for coordinator review.

## Rollout & Health Check
No feature flag. Use disposable overlays to confirm that two syncs deliver one copy. Expect `python3 scripts/verify.py` to print `verify: passed (4 of 4 checks passed)`.

## Picture (T2)
| Step | Result |
|---|---|
| Initialize | Trusted snapshot → isolated claims and reviews |
| Work offline | Scoped ticket records → local queue |
| Reconnect | Sync checks current claims and review history |
| Compatible | Advisory inbox entry, safe to retry |
| Conflict | Explicit reason for coordinator review |

## Decisions already made
Limit offline work by scope and time because snapshots can go stale. Keep delivery separate from approval because live ownership and reviews can change independently.

## Interfaces that must not change
Preserve standard claims and reviews, gate behavior and permissions. Sync may write only to the designated destination inbox and standard empty lock files. Never overwrite decisions, claims, reviews, vault content or protected policy.

## Unknowns
No open decisions in scope.

## Acceptance criteria
| ID | Observable behavior | Test in `scripts/test_offline.py` |
|---|---|---|
| A1 | Initialization isolates standard claims and reviews from the source. Expiry stops new offline work. | `test_init` |
| A2 | Status reflects queued ticket work and permitted continuity or decision metadata. Out-of-scope work and unsafe metadata are rejected. | `test_queue` |
| A3 | Local and SSH sync use the same advisory delivery rules. Repeating a successful sync creates no duplicate. Failed transport leaves work recoverable. | `test_sync` |
| A4 | An overlapping live claim or divergent review history produces an explicit conflict. Neither case overwrites authoritative state or reports a clean reconciliation. | `test_conflict` |

## Plan (T2)
1. Implement isolated initialization and expiry. Exercise A1.
2. Add scoped queue validation and status. Exercise A2.
3. Compare live state and stage idempotent inbox records over both transports. Exercise A3 and A4 and run kit verification.
4. Request an independent external verifier receipt pinned to the reviewed commit. Using two disposable overlays, initialize offline, queue synthetic ticket work, inspect status and sync twice. Confirm one delivery. Introduce a competing claim and a divergent review in separate trials. Confirm each conflict and compare authoritative files before and after each sync.
