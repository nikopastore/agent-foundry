# Friction log (JSONL)

Location: `$FOUNDRY_OVERLAY/state/friction.jsonl`. Only `scripts/friction.py` writes it.

```json
{"at":"2026-12-02T16:00:00Z","repo":"owner/name","category":"type|test|doc|tool|flaky|env",
 "path":"repo/relative/path","summary":"one sentence","repro":"command or step","ticket":null}
```

- `category`: `type` (lying or missing type), `test` (brittle harness), `doc` (wrong/stale doc),
  `tool` (broken CLI/script), `flaky` (non-deterministic check), `env` (setup/seed gap).
- Never store secrets, tokens, or PII.
- Run `python3 scripts/friction.py list` during `/friction-sweep` to cluster recurring hits
  into T1 cleanup tickets.
