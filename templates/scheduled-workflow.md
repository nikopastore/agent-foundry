# Scheduled autonomous workflow (two-job security split)

Use this pattern whenever a scheduled agent job runs in GitHub Actions (for example, weekly
`/friction-sweep` or nightly QA checks). Never put model secrets and repository write tokens
in the same job.

## Job 1 — Analyze (`read-only` + secrets)
- `permissions: contents: read`
- Holds model provider API key(s).
- Runs against a pinned checkout or `$FOUNDRY_OVERLAY` snapshot.
- Writes only a structured JSON artifact (proposal, friction clusters, or ticket payloads) and
  passes it through `scripts/secrets_guard.py`.

## Job 2 — Publish / Open Ticket (`write` + zero secrets)
- `needs: analyze`
- `permissions: contents: read, issues: write, pull-requests: write`
- Holds **no** model API keys or external provider secrets.
- Executes **no** generated or untrusted repository code.
- Downloads the artifact from Job 1, scans it with `scripts/secrets_guard.py`, and opens
  labeled GitHub issues or draft PRs.

## Hard limits
- Triggers: `schedule` and `workflow_dispatch` only (never `pull_request_target` on forks).
- Never auto-merge or push directly to `main` from a scheduled workflow.
