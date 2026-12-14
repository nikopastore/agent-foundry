# Review log line (JSONL, one object per review)

```
{"at":"<UTC ISO-8601>","repo":"owner/name","branch":"<name>","pr":null,"sha":"<head sha reviewed>",
 "tier":"T2","round":1,"author_family":"<model family>","reviewer_family":"<model family>",
 "reviewer_saw":["diff","criteria","verified_assumed"],"lenses":["security","tests"],
 "findings":{"blocker":0,"major":1,"minor":2},"scope":"as_asked|more|less",
 "mistakes":["no-tests"],
 "outcome":"approve|changes|blocked|owner-accepted"}
```

`mistakes` is optional and uses fixed codes (`secret-leak`, `no-tests`, `tautological-test`,
`failing-tests-unfixed`, `security-defect`, `scope-creep`, `invented-primitive`,
`missing-deliverable`, `unverified-claim`, `tier-understated`, `other`).

`pr` is null until a pull request exists; review normally happens before one is opened.
`sha` binds the verdict to a commit. A new commit needs a new line. `reviewer_saw` must never
contain the author's transcript, summary or rationale.

`owner-accepted` records that the owner accepted the open findings of the latest review of
that commit. The line carries `"decision":"<id of the owner's recorded decision>"` and repeats
the findings that were accepted. The last line for that commit must be `changes` or `blocked`.

Round cap: `review_log.py add` enforces at most 2 review rounds per branch (`round <= 2` and at
most 2 consecutive `changes` verdicts on the same branch). Logging `approve` or `changes` past
that cap is refused unless `--owner-approved <decision-id>` is passed (recorded as
`"owner_approved"`). `foundry_gate.py merge` likewise refuses `round > 2` approvals unless
`owner_approved` or `owner-accepted` is present.

Only `scripts/review_log.py` writes this file, and it only appends:

- `review_log.py add ...` appends one checked line.
- `review_log.py set-pr --repo <owner/name> --sha <sha> --pr <n>` appends a copy of the
  latest line for that commit with the pull request number, marked `"amends":"pr"`.
- `review_log.py check` lists every line a reader cannot use.

`scripts/foundry_gate.py merge` reads this file before a merge. It passes only when the
last line written for the head commit is `approve` or `owner-accepted`. A reviewed commit
also speaks for a head that is that commit plus clean merges of the base branch and nothing
else. "Last" is the order of the lines in the file, never the `at` time. The base is given as a
full ref name or a full commit id. The log does not record the base the reviewer compared
against, so a commit stacked on another unmerged branch needs a new review after that
branch merges. `scripts/foundry_gate.py push` checks that the changed files are inside
the branch's claim (`schemas/claim.md`).
