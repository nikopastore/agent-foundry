---
name: grill-me
description: Run a bounded 5-8 question decision-tree interview before writing a T2 or T3 brief so workers never stall on ambiguity.
---
# Grill me

Use before `spec-writer` drafts `docs/specs/<id>/` on any ambiguous T2/T3 ticket (optional
for T1). Goal: lock every open branch of the decision tree in **one** pass.

1. **Read the code first.** Inspect the affected modules and `primitives.md` (if present).
   Never ask the owner a question that the repository already answers.
2. **Map the decision tree.** List unresolved choices across:
   - Scope & non-goals (what stays untouched).
   - Data shapes, contracts, and edge cases (empty, duplicate, concurrent, failed).
   - Reversibility (`two-way door` with flag vs. `one-way door` schema/money/external).
   - Failure and recovery behavior (idempotency, timeouts, degraded mode).
3. **Ask once, tightly (5 to 8 questions max).**
   - Group into numbered questions with a **recommended default** first on each.
   - Phrase so the owner can answer in one tap on a phone (e.g., `1A, 2B, 3: custom...`).
4. **Lock answers.** Copy every settled decision into `## Decisions already made` in
   `templates/change-brief.md` with its reason. Leave zero `[NEEDS CLARIFICATION]` lines.
5. **Hand off** to `spec-writer` (or directly to `/feature` step 4 when the brief is ready).
