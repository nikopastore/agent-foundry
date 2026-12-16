# Garden log (JSONL)

Location: `$FOUNDRY_OVERLAY/state/garden.jsonl`. Only `scripts/garden.py` writes it.

```json
{"at":"2026-12-05T16:00:00Z","repo":"owner/name","pattern":"god-file|footgun|duplication|dead-code|unsafe-cast|boundary-leak|other",
 "path":"repo/relative/path","summary":"one sentence","constraint":"type|lint|convention|codemod|test|prose","ticket":null}
```

- `pattern`: recurring codebase health issue; buffer here instead of fixing one-off symptoms.
- `constraint`: highest enforcement layer in the constraint hierarchy (`type > lint > convention > codemod > test > prose`).
- Secrets are redacted before writing (`scripts/secrets_guard.py`). Never store tokens or PII.
- Run `python3 scripts/garden.py list --min-count 2` during `/garden` or `/weekly-factory-review` to turn systemic clusters into one constraint or T1 ticket.

## Correction history

Use the ordinary add command with --correction ID. Keep the repo, ID and pattern stable.
Log --event seen with --source PATH for the original example and --basis hypothesis (default)
or observed. Use --event fixed --replacement PATH after the change lands. Name the prevention
measure with --constraint. Use only public-safe labels and relative paths.

Record one seen or clean event per relevant change after the fix. For example, a sequence of
seen, fixed, clean, seen gives one recurrence in two opportunities. Only seen events and old
unkeyed observations count as findings. The corrections array in list --json groups by repo
and ID by UTC event time, with append order breaking ties. A new fix resets that window. Use items for prior windows and basis.
Filter by pattern only when the whole correction uses that pattern.

JSON total counts all events. The findings count excludes fixes and clean observations.
