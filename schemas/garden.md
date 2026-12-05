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
