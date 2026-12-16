---
name: bugfix
description: Fix a defect starting from a failing test that reproduces it. Use for any bug ticket.
---
# Bugfix

Steps marked [script] run kit/repo commands. Coordinator holds the claim (`skills/feature/claim.md`).

1. **Tier** from the paths the fix touches (`core/tiers.md`). Stop if scope climbs to a higher tier.
2. **[script] Claim** scope before edits (`docs/specs/<id>/` and `artifacts/<id>/e2e/` at T2/T3).
3. **T2 and T3:** run `/grill-me` if ambiguous, then brief, `plan-checker`, and owner pause before
   writing any code (reproduction test included).
4. **Reproduce** with a failing test for the reported reason. Cannot reproduce = stop and report.
5. **Find the cause**, not the nearest symptom. State in one sentence why the defect was possible.
6. **Fix** the smallest thing that makes the test pass; no unrelated cleanup. Run `/no-comments`
   after the last code edit.
7. **Look sideways:** list all other occurrences. Fix in-scope ones; file `/intake` for the rest.
8. **[script] Verify** after the last change. Any later change requires verify + review again.
9. **End-to-end** (T2, T3): separate `e2e-verifier` as in `/feature` step 10.
10. **Review:** `/review-pr` + tier extra verification (`invariants` at T3).
11. **T2 and T3:** owner summary (`/feature` step 13) before shipping.
12. **[script] Ship & Land:** `scripts/ship_pr.py` pushes and opens PR. `scripts/land_pr.py`
    auto-merges T0/T1/two-way-T2 when gates + CI pass; one-way T2 and T3 wait for **[owner]**.
13. **Kit change:** name the hook, lint or test that would have caught this, or why none applies.
14. **Close out:** record commit link, close ticket, **[script]** release claim.

## Refused excuses
- "Too small to test" -> Every fix starts from a failing reproduction test.
- "Works locally so e2e is unneeded" -> T2/T3 user flows require `e2e-verifier` evidence.
- "Mocked because DB was down" -> A check that could not run is `BLOCKED`, never a pass.

Use the feature journey receipt for user flows (schemas/evidence.md). For repeated mistakes,
use garden.py with a stable --correction ID. Record the source example as a hypothesis unless
observed. Log the replacement on fix and check the next relevant changes for recurrence.
