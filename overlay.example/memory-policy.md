# Memory Policy Template

Configure how agents read and write durable project memory during `/setup`.

## 1. Selected Backend

- **Mode:** `<obsidian | logseq | notion | git-only>`
- **Primary path or workspace:** `<e.g. ~/Documents/Obsidian/WorkBrain or $FOUNDRY_OVERLAY/notes>`
- **Writer role:** `<single-writer coordinator | all local agents | read-only mirror on laptops>`
- **Remote sync:** `<manual push | git commit only | cloud sync>`

## 2. Where Each Artifact Lives

| Information | Authoritative Store | Rule |
|---|---|---|
| Open tasks, PR state, CI checks | Issue tracker / GitHub (`trackers.md`) | Update tracker, not prose notes |
| Architecture decisions, postmortems, retros | Memory backend above | Cite commit SHAs and file paths |
| Specs, task packets, change briefs | Target repo or `$FOUNDRY_OVERLAY/state/` | Delete or archive merged scratch state |
| Agent routing, risk paths, product map | `$FOUNDRY_OVERLAY/` | Never commit private overlay data to `agent-foundry` |

## 3. Capture & Exclusion Rules

- Write facts with dates, file paths, SHAs, and verified outputs. Do not save speculation as fact.
- Never store API keys, tokens, recovery codes, production `.env` values, or customer/employee PII in memory notes.
- Before claiming work is complete or asking the user to repeat context, search the selected memory store first.
