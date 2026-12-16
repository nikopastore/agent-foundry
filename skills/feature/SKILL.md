---
name: feature
description: Build a feature or change from ticket to merge-ready, with process sized to the ticket's tier. Use for any T1 to T3 build ticket.
---
# Feature

Steps marked [script] run kit/repo commands. Steps marked [owner] wait for the owner.
The coordinator holds the ticket's claim. Read `claim.md` before step 2.

1. **Tier** the ticket if it has none (`core/tiers.md`).
2. **[script] Claim** scope before edits; at T2/T3 add `docs/specs/<id>/` and `artifacts/<id>/e2e/`.
3. **Clarify & Brief:** for ambiguous T2/T3, run `/grill-me` first. T1: acceptance line + failing
   test. T2/T3: `spec-writer` writes brief (`docs/specs/<id>/`) with a phone-readable "Picture".
4. **Plan check** (T2, T3): `plan-checker` agent; fix what it finds.
5. **[owner]** T2: owner reads plan. T3: owner approves requirements and plan.
6. **Split check:** if too big for one PR, split now. Compare claims before parallel builders;
   re-take parent claim for kept paths (or release if none), then preflight/take each child.
7. **Packet:** `templates/task-packet.md`. Grow claim first if scope needs more files.
8. **Build** in a fresh worktree from fresh base; write failing test first. For repetitive
   transforms across >5 files, write and run a deterministic codemod/script instead of
   hand-editing. Run `/no-comments` after the last code edit. For uncertain T2/T3, `/arena`
   may run two model families; for two-way optimization targets, use `/hill-climb`.
9. **[script] Verify** locally. Fix and rerun until pass; stop and report if blocked.
10. **End-to-end** (T2, T3): separate `e2e-verifier` writes only to `artifacts/<id>/e2e/`
    (never committed). Cannot start = BLOCKED; no journey = NOT CHECKED with reason.
11. **Extra verification** (T3): held-out, property, replay-twice (money/entitlement), mutation.
12. **Review:** `/review-pr` (add `invariants` at T3). Max 2 rounds; 3rd means stop and re-plan.
13. **Owner summary** (T2, T3): coordinator writes 5-part summary + brief picture for owner only.
14. **[script] Ship PR:** run `scripts/ship_pr.py` (verifies, runs `foundry_gate.py push`, pushes,
    opens/updates PR, logs PR). Fix CI up to 2 rounds, then stop and report.
15. **Merge-ready:** head SHA has latest review `approve` (or `owner-accepted`), verify PASS,
    every required check and e2e PASS (no open `BLOCKED`/`NOT CHECKED` unless owner-accepted).
16. **[script/owner] Land PR:** T0/T1 and two-way T2 auto-merge via `scripts/land_pr.py` once
    step 15 + CI hold. One-way T2 and T3 wait for **[owner]** approval for that exact SHA.
17. **Close out:** archive brief with PR link, update ticket/record, ticket any lasting rule,
    and **[script]** release claim.

## Refused excuses
- "Too small to test" -> Every behavior change needs a test that fails without it.
- "Works locally so e2e is unneeded" -> T2/T3 user flows require `e2e-verifier` evidence.
- "Mocked because DB was down" -> A check that could not run is `BLOCKED`, never a pass.

For user flows, predeclare the journey plan in the packet. Have the independent verifier run
`scripts/journey.py run` on the clean reviewed commit. Pass `--journey-plan` and
`--journey-receipt` to land_pr.py. See schemas/evidence.md. Report only, keep all reviews.
