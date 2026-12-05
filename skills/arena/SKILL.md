---
name: arena
description: Run two different model families on the exact same task packet in parallel worktrees for uncertain T2/T3 work, then let a fresh reviewer pick or graft the winner.
---
# Arena

Use for high-uncertainty T2/T3 architecture or stubborn bugs before `/review-pr`.

1. **Same input:** give two workers from **different model families** the exact same
   `templates/task-packet.md` in two separate worktrees (`feat/<id>-a`, `feat/<id>-b`)
   from the same base SHA.
2. **Independent verify:** both workers run `scripts/verify.py` (and T2/T3 tests) on their
   own branch. Discard any branch that fails `verify` or touches files outside scope.
3. **Blinded judge:** run `scripts/review_packet.py` on both heads, then send both diffs +
   acceptance criteria to a fresh `reviewer` agent (never an author, and no author prose).
4. **Pick or graft:**
   - Pick the cleaner passing diff and close the other worktree.
   - Or graft the better pieces into one clean branch, rerun `verify`, and log a fresh review.
5. **Clean up:** delete the losing branch and worktree before `scripts/ship_pr.py`.
