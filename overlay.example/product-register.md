# Product Register

List each repository or product managed through the factory. Scripts and agents use this table to find verify commands, protected paths, and teammate exclusions.

| Product / Repo | Local Path | Primary Branch | Verify Command | T3 Paths / Systems | Exclude Authors |
|---|---|---|---|---|---|
| `example-app` | `~/dev/example-app` | `main` | `pnpm test && pnpm typecheck` | `auth/`, `billing/`, `migrations/`, `infra/` | `teammate-handle` |

## Notes

- **Exclude Authors:** Branches or PRs opened by these handles are off-limits to autonomous edits (`dispatch_tick.py --exclude-author`).
- **T3 Paths:** Changes here always require explicit owner approval before merge or deploy.
