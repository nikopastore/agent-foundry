# Claude Code Entrypoint

Read `AGENTS.md` first, then `core/FACTORY-CORE.md` and `core/tiers.md`.

- **First-time setup or missing `$FOUNDRY_OVERLAY`:** Load `skills/setup/SKILL.md` and run the interactive `/setup` tuning interview before editing code or running factory automation.
- **Claude Code hooks & allowlist:** Run `python3 scripts/init_overlay.py --print-hooks` (or inspect `hooks/settings.example.json`) to copy the resolved `PreToolUse` (`block-red-alert.py`) and `Stop` (`stop-verify.py`) hook snippet into your `.claude/settings.json` or `~/.claude/settings.json`.
- **Keep this repo clean:** Never store secrets, personal vault paths, or organization-specific rules inside `agent-foundry`. Put them in your private `$FOUNDRY_OVERLAY` directory.
