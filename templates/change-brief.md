# Change brief: <ticket id>

Lives in `docs/specs/<ticket id>/` in the repository. Archived at merge with the pull request
link. Anything that must outlast the change moves into what enforces it: a type, a schema, a
test, a lint rule or a decision record.

## Outcome
<one or two sentences: what is true for the user when this ships>

## Non-goals
<what this change deliberately leaves alone>

## What changes from today
<the delta only; do not describe the whole system>

## Reversibility
- **Door type:** `two-way door (flag/revert)` | `one-way door (schema/money/external contract)`
- **Why:** <what makes rollback safe or unsafe>

## Rollout & Health Check
- **Feature flag:** <flag name, owner, and removal condition; or "n/a">
- **Post-deploy health signal:** <metric, log, or synthetic check proving it works after deploy>

## Picture (T2 and T3)
<one picture the owner can read on a phone in under a minute: a data-flow or component
diagram, a before/after table of a schema or interface, or a screen mock-up. The owner reads
it with the plan and again with the owner summary.>

## Decisions already made
<with the reason for each>

## Interfaces that must not change

## Unknowns
<mark each `[NEEDS CLARIFICATION]` and stop; do not guess>

## Acceptance criteria
| # | Criterion | Test id |
|---|---|---|

## Plan (T2 and T3)
<ordered tasks, each small, each with its test>

## Threat notes (T3)
<what could go wrong silently, and the check that would catch it>
