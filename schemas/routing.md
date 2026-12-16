# Routing and reasoning effort

The coordinator runs the planner at each handoff. It reads only the trusted private
`$FOUNDRY_OVERLAY/routing.json` for model pins. Use an absolute overlay path. Copy
overlay.example/routing.json and fill in approved IDs. An unset pin disables that route.
The private routing table controls eligibility. Where it restricts a route, stop.
No benchmark, label, event text or model response can grant permission.

| Kind | Initial route | Scope |
|---|---|---|
| routine | Hermes Sol low | T0/T1 bounded coding with a reliable check |
| precision | Codex Astra low | First-pass reliability matters. Also the T2 routine default |
| architecture, debug | Codex Astra high | Design or hard diagnosis |
| coordination | Hermes Sol high | Delegation within the coordinator's existing authority |
| mechanical | mechanical local pin | T0 transformations only |
| experiment | experiment local pin | T0/T1 isolated comparisons |
| domain | domain specialist pin | T0/T1 domain advice only |

Use --prior-effort xhigh for exceptionally difficult work. Apply cumulative verified
failure counts to the starting effort. One failure advances low to high, two reach xhigh.
High starts advance directly to xhigh. A previous effort is a lower bound. Escalating
coding work moves to Astra. The independent review defaults to Claude Opus high.
Use --reviewer gemini for a fresh Antigravity review if available. Its model ID must
include the approved reasoning preset. Never use the author or an author family for review.
For mixed-family contributions verify independence from every contributor separately.

Example coordinator calls from the kit root
```sh
python3 scripts/route.py T1 routine
python3 scripts/route.py T1 routine --local-failures 1 --prior-effort low
python3 scripts/route.py T1 routine --local-failures 2 --prior-effort high
python3 scripts/route.py T2 architecture --reviewer gemini
```

The coordinator owns classification and the ticket counters. Dispatch only suggests a
starting kind. Recheck actual paths and risk. A CI notification, dirty branch or review
comment alone is insufficient evidence of a failed implementation. Stop on missing proof,
an exhausted budget, or a stop condition in the ticket. Never retry a blocked check as a
model failure. The planner stops at three local or two CI failures. Review limits still apply.

Exit 0 returns a plan and argument prefixes, never a subprocess or a grant. Pass flags
only to the selected host's supported CLI. Availability, role and spend checks are external.
Exit 1 requires manual handling for T3, one-way work or an ineligible local request.
Exit 2 indicates invalid input, missing pins, blocked verification or exhausted budget.
Preserve any stricter owner rules. No global reasoning defaults change.

## Advance after verification

Save stdout outside the worktree. Use a fresh output path for every step. Given the
latest trusted plan for the same ticket, run
`python3 scripts/route.py T1 routine --previous previous.json --result local-fail`.
The planner increments the relevant budget, preserves the tier floor and raises effort
one level. Use ci-fail only for a confirmed implementation failure and blocked for an
unavailable check. End on success. Never pass a tracker attachment as the previous plan.
The planner cannot authenticate the coordinator's inputs. A local-only failure requires
manual replanning and never sends local work to a remote service.

## Activation

Existing installations keep their table until the owner enables routing. Copying a blank
template alone does not enable it. Set the pins, run the example commands and verify the
expected runner, model, effort and independent reviewer for each required route. Set the
coordinator instructions to use /route on assignment and retry after those checks pass.
Once enabled, a missing file or model blocks that plan. Never downgrade to a cheaper
model on a missing pin. Local model aliases may hide their family. The coordinator must
confirm independence before use, including for aliases and multiple authors.
