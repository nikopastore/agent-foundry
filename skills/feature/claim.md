# Claim

The coordinator reads this file before `/feature` step 2 or `/bugfix` step 2.

**Claim.** One ticket has one claim and one holder: the coordinator session that runs this
skill. Workers and helper agents never run a claim command. They work under that claim, inside
their packet's "Files in scope". Run the commands from the kit root, with `FOUNDRY_OVERLAY` set.
```
python3 scripts/preflight.py --repo '<owner/name>' --path '<p>' --holder '<you>' --branch '<yours>'
python3 scripts/claim.py take --repo '<owner/name>' --ticket '<id>' --path '<p>' --holder '<you>' --branch '<yours>'
python3 scripts/claim.py renew --repo '<owner/name>' --ticket '<id>' --holder '<you>'
python3 scripts/claim.py release --repo '<owner/name>' --ticket '<id>' --holder '<you>'
```
- `<you>` is `<account>@<host>:<session>`. Give one `--path` per path. Quote each value for
  your shell. In a POSIX shell, write an apostrophe as `'\''`, as in `'owner'\''s-notes.md'`.
  Pass a path that starts with `-` as `--path='-notes.md'`.
- Exit 1 is a conflict or a refusal, such as a branch name the script refuses. Stop and report
  its message. Exit 2 is BLOCKED.
- **Take:** preflight the full file set, then take that same set. To grow the set, preflight
  the new full set, then take it again. A take replaces the set. Never take without a preflight.
- **Before each take**, compare the set with the sets of your other tickets. The scripts do not
  compare claims of one holder. Overlapping tickets run one after another.
- **A grown set** gets a tier check before the build goes on. If it reaches a higher-tier
  path, stop and report (core rule 3).
- **Renew** at least every few hours, and always before `expires_at`, until the release.
- **Release** only when the merge shows on the base branch, or when the ticket stops or goes
  back. Release only if a take passed. A failed release is a stop and report.
- **Stop and report** leaves the claim in place while the owner decides. When the owner stops
  the ticket, or it goes back, go to the release step at once.
