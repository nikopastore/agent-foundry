---
name: offline
description: Coordinate a specifically authorized outage with a scoped local overlay, advisory records and conflict checks on reconnect.
---
# Offline operation

1. A connection error is not authorization. Check the owner's explicit outage decision,
   time window, exclusive host and ticket scope. Stop if another host could own this work.
2. Follow schemas/offline.md. Create one private overlay for the outage from the trusted
   read-only snapshot. Never use the snapshot or vault as a writable destination.
3. Check status and expiry before every action. Run normal preflight and claim commands
   against the isolated overlay. Keep the review, approval and routing requirements.
   Missing GitHub, CI or review evidence stays BLOCKED.
4. Queue a start record, decision references and results while holding the matching claim.
   Queue another record after each review. Queue the final result before release.
   Use safe identifiers only. Never include secrets or personal data.
5. On every reconnect check, run sync before assigning work. Stop offline dispatch as
   soon as the authority returns. Check pending counts and conflicts. The authority's
   coordinator must verify every staged record before promoting any continuity notes.
6. Never promote offline approval, replay a decision or replace live claims automatically.
   Preserve the ledger and acknowledgements. Escalate unresolved conflicts to the owner.
