---
name: intake
description: Turn any incoming ask or finding into a complete ticket in the session that sees it. Use when work arrives from the owner, a meeting note, an email or comment, someone else's pull request, or an agent's finding.
---
# Intake

An ask with no ticket is the failure this prevents.

1. **Capture** the ask in its own words with a link to where it came from.
2. **Dedupe & cluster** (triage agent): search open tickets for the same thing; if found, add
   the new source and stop. When >=2 incoming signals hit the same surface or symptom, cluster
   them into one root-cause ticket rather than spawning colliding single-bug workers.
3. **Classify:** product, type, tier (`core/tiers.md`).
4. **Write the acceptance line:** one sentence a test could prove. If you cannot, the ticket
   type is `decision` and it goes to the decision queue (`templates/decision.md`).
5. **Record** the ticket in the authoritative tracker named in the overlay, in that tracker's
   line format, with the tier and the source link.
6. **Queue or park.** P0 (outage, money, data, security) interrupts current work. Everything
   else joins the queue; a ticket waiting on a decision is parked, not held by a worker.
7. **Report** the ticket id back to whoever raised it.

A pull request from another person is intake too: record what it changes and its tier, and ask
the owner how to handle it. Never edit their branch.

Where configured, run /route before assignment. Store the plan privately outside Git.
Recompute it on verified failures using the cumulative ticket counts. Never launch from
a dispatch hint. Critical or irreversible work keeps its owner pause even on repairs.
