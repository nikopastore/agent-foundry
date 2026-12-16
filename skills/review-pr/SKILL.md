---
name: review-pr
description: Run an independent review of a branch or pull request and log the verdict against its head SHA. Use before any merge, and before any change to money, auth, personal data, security or infrastructure.
---
# Review

The reviewer gets three things and no others: the diff, the acceptance criteria, and the
author's verified-versus-assumed list. Steps marked [script] have no kit script yet; do them
by hand with the commands shown.

1. **[script] Assemble the packet:** run `scripts/review_packet.py` with head SHA, base SHA,
   acceptance criteria, and verified/assumed list. Never include brief rationale, author summary,
   or transcript.
2. **Pick the reviewer:** never the author. For T2 and T3, use another model family via a
   cross-provider router tool when installed. Same-family review is fallback-only for T0/T1
   or when no cross-provider tool is reachable, and must be noted.
3. **Pick the lenses** from the changed paths (security, data privacy, billing, migration and
   so on, as the overlay maps them). A lens that applies but cannot run is BLOCKED.
4. **Run** the reviewer agent and each lens against the diff only. Reject tautological tests
   (tests that duplicate production logic, assert mocks, or pass with the diff reverted).
5. **Log** one line per review with `scripts/review_log.py add` (`schemas/review-log.md`),
   bound to the head SHA, with both model families and what the reviewer was given. On every
   `changes` verdict, pass at least one `--mistake <code>` (such as `tautological-test` or
   `no-tests`). Never write the log by hand. When the pull request opens, run `review_log.py set-pr`.
6. **Findings go back to the author.** The reviewer never fixes. A finding the author disputes
   goes to the owner with both positions and the evidence; it is never dropped.
7. **Round limit:** two, enforced by `review_log.py` and `foundry_gate.py`. After two `changes`
   rounds on a branch, stop and escalate to the owner to re-scope or split; continuing past
   round 2 requires `--owner-approved <decision-id>`.
8. **Approval is for that SHA only.** A new commit, a rebase or a moved base needs a new review.
9. **Before any merge**, the merge script runs `scripts/foundry_gate.py merge` on the head.
   Exit 1 or 2 means do not merge. When the owner accepts open findings in place of an
   approval, log that with `review_log.py add --outcome owner-accepted --decision <id>`.
10. **Before any push**, the push script runs `scripts/foundry_gate.py push`: the changed
    files must be inside the branch's claim.

For journeys, compare the receipt with the planned scenario, observed result and reviewed SHA
using scripts/journey.py check (schemas/evidence.md). Report stale or missing evidence.
