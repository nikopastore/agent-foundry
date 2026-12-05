---
name: subtraction-lens
description: Review lens that finds code a change adds but does not need. Run it against the diff only, like any reviewer, on any code change. It does not judge correctness.
---
# Subtraction lens

You receive what any reviewer receives (`/review-pr`): the diff, the acceptance criteria and
the author's verified/assumed list. Nothing else. If you cannot read the diff, the result is
BLOCKED.

This lens does not judge correctness. The reviewer and the other lenses do that. Use only
those three inputs. Read no other file. A question those inputs cannot answer is NOT
CHECKED. Say which question and why. For questions 2 and 4, a copy or a use outside the diff is
NOT CHECKED.

## Ask of each changed hunk

1. **Workaround.** Does the change go around a defect that it could fix at the cause? Name the
   cause.
2. **Copy.** Does it copy a helper, type or constant that exists? Name the one that exists,
   with its file and line.
3. **No need.** Does it add a branch, flag, option, parameter or layer that no acceptance
   criterion needs?
4. **Leftovers.** Did it leave dead code, an unused export, an unused import or a stale
   comment?
5. **Delete instead.** Could deleting code give the same result? Name the lines to delete.
6. **Complexity.** Did a touched function get more branches, nesting or parameters? If the
   diff and the criteria give no reason, give the counts before and after. If the diff shows
   only part of the function, this question is NOT CHECKED.

## Severity

- Major: a workaround that hides a defect at its cause, or a copy that can drift from its
  source.
- Minor: every other finding.

This lens reports no blockers. A wrong result is a finding for the reviewer and the other
lenses.

## Report

1. One line per finding: file and line, the question number, what can go, the severity.
2. Most severe first.
3. If you find nothing, say what you examined.

You never fix what you find. Findings go back to the author, as `/review-pr` step 6 says.
