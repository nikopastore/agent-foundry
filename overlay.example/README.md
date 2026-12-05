# Private Overlay Example

Everything specific to one organization or personal setup lives outside `agent-foundry` in a private folder pointed to by `FOUNDRY_OVERLAY`. Run `python3 scripts/init_overlay.py --overlay ~/.config/foundry-overlay` (or invoke `/setup`) to scaffold your own copy from these templates.

| File or Folder | Purpose |
|---|---|
| `protected-paths.json` | Paths the red-alert hook blocks (`protected`, `protectedAbsolute`) and paths forced to T3 (`tier3`) |
| `routing-table.md` | Which installed agent/subscription handles planning, T0-T3 coding, independent review, and research |
| `memory-policy.md` | Durable memory backend (Obsidian, Logseq, Notion, or git-only) and capture/redaction rules |
| `product-register.md` | Repositories, primary branches, verify commands, T3 domains, and teammate exclusions |
| `trackers.md` | Issue tracker, PR auto-merge policy, concurrency caps, and optional recurring schedules |
| `state/` | Active claims, heartbeats, review log, run log, friction log, and garden buffer |
| `reviews/` | Saved review verdicts |
| `golden/` | Private golden evaluation tasks (`golden/README.md`) |
