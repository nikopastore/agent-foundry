# Primitives catalog: <product / repository>

Keep one short entry per blessed building block. Agents compose from these instead of
inventing new helpers; `reviewer` flags diffs that bypass them.

## Four maintenance moves
- **Create** a primitive when three features re-implement the same pattern.
- **Combine** overlapping helpers into one canonical entry point.
- **Delete** deprecated primitives once zero call sites remain.
- **Expand** an existing primitive rather than adding a near-duplicate.

## Catalog

| Domain | Canonical primitive | Path / symbol | Invariant it enforces |
|---|---|---|---|
| Tenancy / scope | `<helper>` | `<path#symbol>` | `<rule>` |
| Money / integer cents | `<helper>` | `<path#symbol>` | `<rule>` |
| Idempotency / outbox | `<helper>` | `<path#symbol>` | `<rule>` |
| Auth / permissions | `<helper>` | `<path#symbol>` | `<rule>` |
| Validation / errors | `<helper>` | `<path#symbol>` | `<rule>` |
| UI / design tokens | `<helper>` | `<path#symbol>` | `<rule>` |

## Do not invent
- <e.g., Do not query org scope with `soleOrgId()` when venue/org is known.>
- <e.g., Do not format currency with floats; use integer cents helpers.>
