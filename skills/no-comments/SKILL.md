---
name: no-comments
description: Cut the comments a branch adds to source code and flag the code that needed them. Use on every pull request branch before verify, from /feature and /bugfix, or by hand on a named branch.
---
# No comments

Adapted from the pstack `no-comments` skill. `UPSTREAM.md` gives the source and the changes.
Code says what it does. A comment that explains our own code shows that the code needs a
better name, type or shape.

Scope: the comment lines the branch adds against its base. Never a comment the base already
had. Never a file outside the ticket's claim. Steps marked [script] are commands.

1. **[script] Scope:** `python3 scripts/comment_only.py added --repo <worktree>
   --base origin/<base> --head HEAD`. If it lists no lines, report "no added comments" and stop.
   No commit is needed: CI passes a branch that adds no comments. Otherwise record
   `git rev-parse HEAD` as <head before the cut>. List lines outside TS/JS/Python for the owner.
2. **Cut:** start the comment-cutter agent with the worktree, the base and the TypeScript,
   JavaScript and Python lines. It deletes comments, never code, and reports keeps and flags.
3. **Audit its report** against the keep list in `agents/comment-cutter.md`. Restore a cut
   comment only when a keep rule names it and the code proves the rule applies. A keep that no
   rule names is cut. When in doubt, cut. Rerun once with the fault named. If the second report
   is also wrong, run `git restore .` in the worktree to discard the cutter's edits, then stop
   and report the skill as failed. Never commit a partial cut.
4. **Commit** the cut by itself, exactly: `git add -u && git commit -m "chore: cut added
   comments" --trailer "No-comments: cut <n>, kept <m>"`. When nothing is cut, use
   `git commit --allow-empty -m "chore: no comments to cut" --trailer "No-comments: cut 0,
   kept <m>"` and skip step 5. Repository CI fails an owner comment added after this trailer.
5. **[script] Check** the cut commit for known problems. Once on each host, run
   `scripts/selftest_comment_only_ts.py` with `FOUNDRY_TYPESCRIPT` set. Then run
   `python3 scripts/comment_only.py check --repo <worktree> --base <head before the cut>
   --head HEAD --added-from origin/<base> --added-to <head before the cut>
   --typescript <worktree or main checkout>/node_modules/typescript`.
   FAIL: fix it in a new commit with `--trailer "No-comments: fix"` (the new latest marker) and
   run the check again. BLOCKED: stop and report. REVIEW (exit 3, never a pass): show the owner
   `git diff <head before the cut> HEAD` and the REVIEW lines; push only on the owner's yes.
6. **Flags:** each `MUST-RESHAPE` flag names a symbol in scope and the change that makes the
   comment unneeded: rename, extract, type or test. Do not fix flags in the cut commit. List
   them for the owner. A flag outside the ticket's scope goes to `/intake` as a new ticket.
7. **Constraint comments** ("do not remove", "talk to X first") stay. Offer the owner the
   cheapest check that enforces each one: a type, a test or a lint rule. On the owner's yes, add
   the check in its own commit and cut the comment.
8. **Report:** lines cut, keeps with their rule, flags, constraint offers, the step 5 result.

## Sweep

Only when the owner asks, on the folders the owner names. A sweep cuts comments that are
already on main, whoever wrote them. Never start one from /feature or /bugfix.

1. Make a worktree from fresh `origin/main` on branch `chore/comment-sweep-<date>`.
2. **[script] Scope:** `python3 scripts/comment_only.py list --repo <worktree> --rev HEAD
   --path <folder>` (one `--path` for each folder).
3. Do steps 2, 3 and 6 above with this list, split as in step 1. The keep rules are the same.
   Constraint comments stay; list them for the owner. An approved check goes in its own pull
   request, never on the sweep branch, because the sweep must change only comments.
4. **Commit** as in step 4, with the subject `chore: sweep comments in <folders>`.
5. **[script] Check:** `python3 scripts/comment_only.py check --repo <worktree> --base
   origin/main --head HEAD --path <folder>` (the same `--path` list as step 2), with
   `--typescript` as in step 5 above, without `--added-from`, results as in step 5. On REVIEW,
   open a pull request. It changes other authors' lines: it merges only on the owner's yes.
