---
name: setup
description: Interactive first-time tuning session to inspect the user's tools, configure memory systems (Obsidian, Logseq, Notion, git-only), map multi-agent model subscriptions, scaffold FOUNDRY_OVERLAY, and install skills.
---
# Initial Setup & Tuning Session

Run this once per user (or new machine) before starting factory work. Keep the repo clean: all personal choices go into `$FOUNDRY_OVERLAY`, never inside `agent-foundry`.

## 1. Detect Before Asking

Run `python3 scripts/init_overlay.py --detect --json` first. Inspect installed agent CLIs (`claude`, `codex`, `cursor`, `opencode`, `gemini`), tracker CLIs (`gh`, `glab`), existing vaults (`~/Obsidian`, `~/Documents`), and whether `FOUNDRY_OVERLAY` is already set. Never ask for paths or tools detection already answered.

## 2. Run One Bounded Tuning Interview (6-8 Questions Max)

Ask numbered questions with a **recommended default** first so the user can reply briefly:

1. **Private overlay location:** Where should private config and state live outside this repo? (Recommended: `~/.config/foundry-overlay`).
2. **Subscriptions & model routing:** Which coding agents/models do you pay for (`Claude`, `Codex/GPT`, `Gemini`, `Cursor`, `OpenCode`, local models)? Assign separate author vs. independent reviewer models across Planning, T3, T1/T2, T0, and Research.
3. **Memory system:** What durable knowledge store should agents use — **Obsidian** vault path, **Logseq**, **Notion** MCP, or **git-only** (`$FOUNDRY_OVERLAY/notes/`)? Confirm single-writer vs. multi-machine sync and secret/PII exclusions.
4. **Repositories & verify commands:** Which repos will the factory manage, what is each primary branch, and what command proves a change passes?
5. **High-risk paths (`tier3`) & protected files:** Which paths require T3 owner approval (auth, billing, migrations, infra) and which local paths should hooks block from modification?
6. **Teammate exclusion handles:** Are there teammates whose open branches or PRs agents must never edit (`--exclude-author`)?
7. **Autonomy, hooks & tracker:** Confirm issue tracker (`gh`, Linear, Jira, or Markdown), auto-merge on ready T0/T1/two-way-T2 PRs vs. manual T3, max open PR cap (`3`), and Claude/Git hooks installation.
8. **Optional automations:** Enable scheduled `/dispatch`, `/weekly-factory-review`, or `/garden`, or keep everything on-demand?

## 3. Scaffold & Write Overlay Config

1. Run `python3 scripts/init_overlay.py --overlay <chosen-path>`.
2. Write the user's settled choices into `routing-table.md`, `memory-policy.md`, `product-register.md`, `protected-paths.json`, and `trackers.md` inside `<chosen-path>`.
3. If using Claude hooks, run `python3 scripts/init_overlay.py --print-hooks` and merge the `PreToolUse` and `Stop` blocks into `.claude/settings.json` or `~/.claude/settings.json`.

## 4. Install Skills & Verify

1. Run `python3 scripts/install_skills.py` (or `--target <tool>` for specific CLIs).
2. Remind the user to persist `export FOUNDRY_OVERLAY=<chosen-path>` in their shell profile (`~/.zshrc` or `~/.bashrc`).
3. Run `python3 scripts/verify.py` inside `agent-foundry`, report verified results, and summarize the active overlay setup.
