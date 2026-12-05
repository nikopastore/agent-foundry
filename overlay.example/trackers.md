# Trackers & Automation Policy

Define where tickets live and how much autonomy agents have per risk tier.

## 1. Issue & PR Tracker

- **Tracker:** `<github | linear | jira | local-markdown>`
- **CLI / Integration:** `<gh | linear-cli | mcp | none>`
- **Status flow:** `todo` -> `in-progress` -> `in-review` -> `done`

## 2. Autonomy & Concurrency Caps

- **T0 / T1 PRs:** `<auto-merge with --auto --squash --delete-branch | manual merge>`
- **Two-way T2 PRs:** `<auto-merge after review + CI | manual merge>`
- **One-way T2 / T3 PRs:** Always `MANUAL` until exact-SHA owner approval.
- **Max open PRs per repo:** `3`
- **Max parallel agents on disjoint files:** `3`

## 3. Optional Recurring Schedules

- **PR dispatcher (`/dispatch`):** `<disabled | cron expression>`
- **Weekly health & harness review (`/weekly-factory-review`):** `<disabled | cron expression>`
- **Codebase gardening (`/garden`):** `<disabled | cron expression>`
