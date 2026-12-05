---
name: data-change
description: Plan and verify schema migrations and data backfills safely with expand/backfill/switch/contract phases, verification queries, and rollback SQL. Always T3.
---
# Data change

All schema changes and migrations are **T3** (`core/tiers.md`). Never edit a published
migration on `main`; always create a new timestamped migration.

1. **Plan in 4 safe phases:**
   - **Expand:** add new nullable columns, tables, or indexes (`CONCURRENTLY` where needed).
   - **Backfill:** copy/populate rows in bounded idempotent batches.
   - **Switch:** update application code to read/write the new shape (dual-write if needed).
   - **Contract:** drop old columns/tables only in a **later** release after zero old reads.
2. **Never break running code:** do not drop or rename a column or table in the same release
   that stops writing it.
3. **Require verification & rollback per phase:** write the exact SQL verification query
   (expected row count / constraint check) and exact rollback command in `change-brief.md`.
4. **Least-privilege check:** update runtime role grants (for example `app-role.sql`) and
   confirm runtime code never falls back to the migration owner role.
5. **Disposable DB proof:** test on an empty disposable database: migrate, apply runtime role,
   seed, run integration tests, check drift, rerun idempotently, and drop the disposable DB.
6. **[owner] Shared or production execution:** never apply against shared or production DBs
   without explicit owner approval for that exact migration SHA.
