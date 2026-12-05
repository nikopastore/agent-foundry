# Risk tiers

Set at intake from the paths a change touches and what a wrong result would cost. The tier
decides the brief, the human pause, the review and the verification. It never goes down
during a task.

| Tier | Typical change | Reversibility | Brief | Human pause | Review | Extra verification | Auto-merge |
|---|---|---|---|---|---|---|---|
| T0 trivial | copy, docs, fixtures, lint | two-way | none | none | spot-check of the diff | verify | yes (`land_pr.py`) |
| T1 standard | a bug or feature in one package, no sensitive path | two-way | acceptance line and a failing test | none | one fresh reviewer, plus lenses | verify | yes (`land_pr.py`) |
| T2 significant | several packages, new endpoint/dependency, user flow | two-way or one-way | change brief and plan | owner reads plan | fresh another-family reviewer, plus lenses | verify; separate e2e run | two-way: yes after e2e; one-way: owner |
| T3 critical | money, entitlement, admission, auth, PII, migrations, infra, release | one-way | full brief: requirements, design, tasks, threat notes | owner approves requirements and plan | another-family reviewer, all matching lenses, invariants | held-out, property, replay-twice, mutation | owner approval required |

## Which paths are T3

The overlay lists them per repository (`protected-paths.json`, key `tier3`). When a path is not
listed, ask: if this value were wrong, would anyone see an error? If the answer is no, it is T3.

## Requirements form for T3

`WHEN <event> THE SYSTEM SHALL <behaviour>`. Each line carries the id of the test that proves
it. At least one line per money, entitlement or admission change is a property that holds for
all inputs, not a single example.
