# Hooks

Nothing here installs itself. Copy the hooks and safe allowlists from
`hooks/settings.example.json` into your harness settings (for example `~/.claude/settings.json`).

| File | What it does | Status |
|---|---|---|
| `block-red-alert.py` | PreToolUse hook. Blocks (`exit 2`) red-alert shell commands (`terraform apply`, force-push, direct push to `main`, `git reset --hard`, `--no-verify`, `release.yml mode=apply`, `prisma migrate deploy`, `DROP`/`TRUNCATE`, `rm -rf /`) and writes to `$FOUNDRY_OVERLAY/protected-paths.json` (`protected` and `protectedAbsolute`, resolving symlinks). Fails closed on invalid input. | Tested: `scripts/test_block_red_alert.py` |
| `stop-verify.py` | Agent Stop hook. Runs `scripts/verify.py` of the current repository when an agent ends its turn, up to 3 failed rounds before escalating to the owner. | Tested: `scripts/test_stop_verify.py` |
| `git/pre-commit` | Runs `scripts/verify.py` before a commit. | Install by hand |
| `settings.example.json` | Example harness registration for `PreToolUse`, `Stop`, and safe command-prefix allowlists. | Template |

## Known limits

- `block-red-alert.py` does not inspect arbitrary scripts executed indirectly; CI, GitHub branch
  protection, and `scripts/foundry_gate.py` remain the authoritative server/merge gates.
- `stop-verify.py` reads `session_id` and `cwd` from JSON on stdin and tracks rounds under
  `$XDG_STATE_HOME/agent-foundry/stop-verify/<session id>`.
- `git/pre-commit` runs verify on the working folder; `git commit --no-verify` is blocked by
  `block-red-alert.py` when registered in the agent harness.
