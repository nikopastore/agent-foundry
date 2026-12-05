# Agent Foundry Entrypoint

## First-Time Setup (Read This First)

If the user gives you this repository to set up for their workflow, or if `FOUNDRY_OVERLAY` is unset or missing `routing-table.md` or `protected-paths.json`, read `skills/setup/SKILL.md` and run the `/setup` tuning session immediately.

During `/setup`, detect installed coding CLIs and tools, interview the user with bounded questions about their model subscriptions, memory system (Obsidian, Logseq, Notion, or git-only), repositories, high-risk paths, teammate branches to leave untouched, autonomy/hooks preferences, and optional automations, then scaffold their private overlay with `python3 scripts/init_overlay.py` and link skills with `python3 scripts/install_skills.py`.

## Daily Operation

1. Read `core/FACTORY-CORE.md` and `core/tiers.md`.
2. Read the active overlay at `$FOUNDRY_OVERLAY` (`product-register.md`, `routing-table.md`, `memory-policy.md`, `protected-paths.json`, `trackers.md`).
3. Load only the skill in `skills/*/SKILL.md` needed for your current step.
4. Keep personal organization data, credentials, and host-specific paths in `$FOUNDRY_OVERLAY`, never inside `agent-foundry`.

## Repository Checks

- Full kit check: `python3 scripts/verify.py`
- Secret scan: `python3 scripts/secrets_guard.py scan .`
- Install skills globally: `python3 scripts/install_skills.py`
