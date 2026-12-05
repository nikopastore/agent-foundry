---
name: release
description: Prepare, gate, verify, and roll back production releases safely with explicit owner approval for apply steps and post-deploy health checks.
---
# Release

Production releases are **red-alert** actions (`core/FACTORY-CORE.md` rule 12).

1. **Pre-flight:** confirm target `main` SHA is clean, CI is green, and no unmerged T3
   migrations or open incidents block the release.
2. **Plan only first:** dispatch the repository's release plan workflow (`mode=plan`) for the
   exact `main` SHA and inputs the owner named. Never run `apply` on your own.
3. **Owner packet:** send the owner the plan run URL, exact commit SHA, included PRs/risks,
   expected blast radius, and the exact rollback command or flag.
4. **[owner] Apply:** dispatch `mode=apply` **only** after the owner explicitly approves that
   exact plan run id in chat. A new plan run or moved SHA invalidates prior approval.
5. **Post-deploy health check:** check the health endpoint, error logs, and synthetic smoke
   signal listed in the change briefs (or release checklist) within 5–10 minutes of apply.
6. **Rollback fast:** if any health signal degrades, switch the feature flag off or prepare
   the exact rollback step and alert the owner at once; open `/incident` if impact occurred.
