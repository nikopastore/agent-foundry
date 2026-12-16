# AF-40 change brief

## Outcome
The coordinator can choose a worker, an independent reviewer and an effort level for each invocation. A failed check can justify more effort within the existing retry budget.

## Non-goals
No automatic launches, permission changes, new gates or changes to global model settings.

## What changes from today
Dispatch already plans starts and repairs. Add routing hints to the JSON for those actions. Add `scripts/route.py` to read model pins from private `routing.json` and return argument vectors for the coordinator.

## Reversibility
T2, two-way door. Revert the CLI and dispatch additions together. Existing dispatch inputs need no migration.

## Rollout & Health Check
No feature flag. Run the route and dispatch tests with synthetic inputs. Expect `python3 scripts/verify.py` to print `verify: passed (4 of 4 checks passed)`.

## Picture (T2)
| Coordinator input | Recommendation |
|---|---|
| Routine or precision work | Start low |
| Architecture | Start high |
| Verified failed round | Raise effort up to xhigh, observe existing caps |
| Blocked check or exhausted budget | Stop |
| Mechanical work | Local route |
| Experiment or domain question | Experiment or domain advice |
| Critical or one-way work | Manual handling |

## Decisions already made
Keep model pins private so each installation controls its choices. Select a different model family for review to preserve independence. Treat routing as advice so the coordinator retains launch authority.

## Interfaces that must not change
Preserve dispatch action selection, capacity, escalation rules, retry limits, permissions and approval gates.

## Unknowns
No open decisions in scope.

## Acceptance criteria
| ID | Observable behavior | Test |
|---|---|---|
| A1 | Routine and precision start low, architecture starts high. Mechanical, experiment and domain requests follow their designated routes. Critical and one-way work stay manual. | `test_routes` |
| A2 | Verified failures raise effort monotonically until xhigh. No retry follows a blocked check or exceeds existing caps. | `test_limits` |
| A3 | The selected reviewer belongs to a different model family from the worker. | `test_review` |
| A4 | Private model pins appear in the intended invocation arguments. The CLI launches no worker or reviewer. | `test_argv` |
| A5 | Dispatch JSON carries hints on `start_ticket` and `heal_pr` while preserving existing action selection and limits. | `scripts/test_dispatch_tick.py` |

## Plan (T2)
1. Implement selection and bounded escalation. Exercise A1–A2 in `scripts/test_route.py`.
2. Resolve independent review and construct invocation arguments. Exercise A3–A4 in the same suite.
3. Add dispatch hints and exercise A5. Run the kit checks.
4. Request a pinned external verifier receipt for the reviewed commit. In a disposable overlay, route a routine start, a verified failed repair and a blocked repair. Expect low initial effort, increased effort for the failure and no retry for the block. Confirm a distinct review family and no process launch.

The coordinator supplies cumulative verified local and CI failures separately. A dirty branch, review round or CI notification alone supplies no verified failure count. Dispatch preserves the action and withholds automatic repair advice on critical, one-way or unclassified work. The routing table sets eligibility. Private pins supply model IDs within those limits. Missing pins or an unavailable review family stop the handoff.
