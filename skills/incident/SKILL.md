---
name: incident
description: Handle a production incident from first signal to postmortem. Use on user-visible impact, any data loss, any rollback, a failed production migration, or anything monitoring missed.
---
# Incident

1. **Make it safe first.** Roll back, switch the flag off, or scale. Diagnose after. Changing
   production needs the owner's approval for that action; prepare the exact step and ask.
2. **Impact statement:** who is affected, what they see, since when. Plain words.
3. **Evidence:** logs, metrics, recent deploys and merges. Read them; do not recall them.
4. **Options** to the owner, recommendation first, each with its risk.
5. **Confirm recovery** with the same signal that showed the problem.
6. **Postmortem** within two working days (`templates/postmortem.md`). Blameless. The same
   template whether a person or an agent caused it.
7. **Every action is a ticket** with an owner, through `/intake`.
8. **Kit change:** the hook, lint, test, alert or skill that changes, or the reason none does.
