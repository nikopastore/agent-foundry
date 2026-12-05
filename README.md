# agent-foundry

A small kit for one engineer directing many AI coding agents: a short core file every agent
loads, workflow skills, read-only helper agents, tested blocking hooks, and templates for the
documents the work produces.

Status: 1.0.0 (MIT). Run `/setup` once per machine to build your private overlay.

## Quick Start (Give This Repo to Your Agent)

Point Claude Code, Codex, Cursor, OpenCode, or Antigravity at this repository and paste:

> Read `AGENTS.md` and run `/setup` to inspect my machine, ask me about my memory system (such as Obsidian) and coding agent subscriptions, scaffold my private `FOUNDRY_OVERLAY`, and install the skills.

Or run the manual scaffold commands directly:

```sh
python3 scripts/init_overlay.py --overlay ~/.config/foundry-overlay
export FOUNDRY_OVERLAY=~/.config/foundry-overlay
python3 scripts/install_skills.py
python3 scripts/init_overlay.py --print-hooks
```

## Principles

1. Verification is the product. The owner keeps the checks and the ship or block decision.
2. An agent gets as much freedom on a path as the automated checks on that path can catch.
3. Process scales with risk (tiers T0 to T3).
4. A machine enforces what a machine can check. Prose holds only judgment.
5. The author never grades the work.
6. Agents load little: the core file, then the one skill for the job.
7. Every mistake changes the kit, or gets a written reason why not.

## Layout

| Path | What |
|---|---|
| `AGENTS.md`, `CLAUDE.md` | Agent entrypoints that trigger `/setup` when `FOUNDRY_OVERLAY` is unset |
| `core/FACTORY-CORE.md` | The only text every agent loads |
| `core/tiers.md` | Risk tiers and what each one requires |
| `agents/` | Helper agent definitions with tool limits |
| `skills/` | Workflow skills, one folder each (starts with `/setup` for first-time tuning) |
| `skills/asd-ste100/` | Vendored writing skill (Simplified Technical English). See its `VENDOR.md` |
| `skills/no-comments/` | Cuts the comments a branch adds. Adapted from pstack, see its `UPSTREAM.md` |
| `scripts/comment_only.py` | Lists a branch's added comments (or every comment, for a sweep) and checks a cut in TypeScript, JavaScript and Python files for known problems. A person reads every cut |
| `scripts/verify.py` | The verify command for this repository. See Verify below |
| `scripts/acceptance.py` | Checks a ticket's acceptance file: no item may stay open |
| `scripts/foundry_gate.py` | Push and merge gates: claims, `protected`/`tier3` paths, acceptance, review verdicts |
| `scripts/review_packet.py` | Builds the blinded `/review-pr` packet without author rationale/transcripts |
| `scripts/ship_pr.py` | Runs verify, `foundry_gate.py push`, pushes branch, opens/updates PR, sets PR in review log |
| `scripts/land_pr.py` | Runs `foundry_gate.py merge`, verifies required CI on exact head, squash-merges, releases claim |
| `scripts/dispatch_tick.py` | Read-only multi-ticket coordinator planner (`cleanup`, `heal_pr`, `start_ticket`, `escalate`) |
| `scripts/run_log.py` | Append-only TSV `show-me-your-work` log and mobile summary (`schemas/run-log.md`) |
| `scripts/friction.py` | Logs and clusters recurring agent friction (`schemas/friction.md`) |
| `scripts/garden.py` | Buffers and clusters recurring codebase anti-patterns (`schemas/garden.md`) |
| `scripts/transcript_mine.py` | Mines past agent transcripts for user corrections and `/recall` context |
| `scripts/sample_commits.py` | Samples landed commits (largest + deterministic random) for `/sample-audit` |
| `scripts/metrics.py` | Reports round-1 approval rate, mean review rounds per tier, top mistakes, and friction hotspots |
| `scripts/eval_golden.py` | Validates and scores golden tasks in `$FOUNDRY_OVERLAY/golden/` (scrubbed env) |
| `scripts/secrets_guard.py` | Zero-dependency secret scanner and redactor (wired into `ship_pr`, `review_packet`, `run_log`, `garden`, `transcript_mine`, `pre-commit`) |
| `scripts/test_integrity.py` | Blocks deleted, skipped, or weakened tests in branch diffs (wired into `ship_pr`) |
| `scripts/dep_check.py` | Gates new dependencies by tier and rejects unpinned or URL specs (wired into `ship_pr`) |
| `scripts/init_overlay.py` | Scaffolds `$FOUNDRY_OVERLAY` from templates, detects installed CLIs, prints resolved hooks |
| `scripts/install_skills.py` | Idempotently symlinks `skills/*` into Claude, Codex, Cursor, and Antigravity |
| `scripts/ste-report.py` | Runs the STE linter over this repository's Markdown. Report-only |
| `hooks/` | `block-red-alert.py`, `stop-verify.py`, `git/pre-commit`, and `settings.example.json` |
| `templates/` | Task packet, change brief, primitives catalog, scheduled workflow, postmortem, runbook page, ADR, decision |
| `schemas/` | Formats for review log, heartbeats, acceptance, state, run-log, friction, and garden |
| `overlay.example/` | Private overlay templates (`routing-table`, `memory-policy`, `product-register`, `trackers`, `golden/README.md`) |

## The overlay

This repo is generic. Everything specific to an organisation lives in a private overlay
directory that this repo never contains: the product register, the routing table, protected
path lists, state files, the review log, golden tasks. Point `FOUNDRY_OVERLAY` at it.
`overlay.example/` shows the shape.

## Verify

Run `python3 scripts/verify.py`. It runs the unit tests, the frontmatter check, the line limits
for the files agents load, and the writing report. It prints one line for each check, then a
VERIFIED and NOT CHECKED block for the report. Exit 0 is a pass, exit 1 is a failed check,
exit 2 is BLOCKED: a check could not run. A skipped test or an expected failure fails it.
The one exception is `PLATFORM_SKIPS` in `scripts/verify.py`: a named test that skips with its listed
reason, on a host where verify itself confirms the listed fact (for example no `/dev/full`), passes.
Verify names each such test in its message and lists it under NOT CHECKED as not run on this host.
The fact "no node on PATH" comes from the PATH that verify runs with, so the caller controls it.
Review must ask why a run that skips the node tests had no node.
Verify does not see a deleted test file or test method, `scripts/test_verify.py` included: the
count of tests goes down and the run still passes. Review must look for deleted tests.
Verify removes `scripts/` and the current folder from its own import path, so a file such as
`scripts/json.py` does not run inside verify or inside the writing report that verify starts.
The tests may be written by the agent whose work verify grades. Verify runs that test code and
does not contain it: test code can change the result that verify reads. A reviewer must read
every change to a test file.

## Hooks

`hooks/block-red-alert.py` is a PreToolUse hook that blocks red-alert shell commands and writes
to `$FOUNDRY_OVERLAY/protected-paths.json` (`protected` and `protectedAbsolute`, resolving
symlinks). `hooks/stop-verify.py` runs the verify command when an agent ends its turn, and
`hooks/git/pre-commit` runs it before a commit. `hooks/settings.example.json` (or `python3 scripts/init_overlay.py --print-hooks`) shows how to
register both hooks and allowlist safe daily command prefixes. See `hooks/README.md`.

## Not written yet

`test-integrity` runtime hook (draft on `hooks-draft`; diff check runs in `scripts/test_integrity.py`);
the tracker mirror.

## Writing check (pilot)

Run `python3 scripts/ste-report.py` from the repository root. It lists every finding and a
count by rule. Findings never fail it. Exit code 2 means the check could not run: report that
as BLOCKED, not as a pass. It also stops with BLOCKED when a vendored skill file no longer
matches the SHA-256 in `skills/asd-ste100/VENDOR.md`. Tests:
`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts/test_ste_report.py`. The verify command runs every `scripts/test_*.py` file.
