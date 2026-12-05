---
name: create-verification-skill
description: Build a deterministic per-repo verification CLI and non-prod auth seam so e2e-verifier runs journeys without asking the owner for logins or manual clicks.
---
# Create verification skill

Keep runtime setup deterministic and keep secrets outside agent context.

1. **One command per repo:** add `scripts/verify-e2e.<sh|py|ts>` (documented in `AGENTS.md`)
   that boots the local/staging target on an isolated port, seeds deterministic test data,
   and tears down cleanly on exit.
2. **Non-prod auth seam:** provide a dev/test-only session mint or seed-login helper inside the
   verification runner so browser journeys start authenticated without raw passwords, OTPs, or
   production credentials in prompts. Never expose or enable this seam in production builds.
3. **Output contract:** accept `--artifacts <dir>` and write only to that folder:
   - Playwright trace/screenshots + redacted request/response log + stdout/stderr cut to run.
   - Mask tokens, cookies, emails, phones, and keys before saving.
4. **Exit codes:** `0` = journey PASS, `1` = assertion FAIL, `2` = BLOCKED (cannot boot/seed).
5. **Browser profiles:** for internal dashboards without a dev seam, document one persistent
   non-prod browser profile the owner signs into once so sessions survive across runs.
6. **Verify the verifier:** intentionally break one step of the journey and confirm the script
   exits `1` before trusting a `0`.
7. **Bounded fuzz flag:** for UI journeys, support an optional `--fuzz` pass (10–15 exploratory
   actions on touched routes) that exits `1` on uncaught console errors or unexpected 5xxs.
