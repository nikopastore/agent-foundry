# Claim file (one JSON file per repository and ticket)

Location: `$FOUNDRY_OVERLAY/state/claims/<sha1 of repo, NUL, ticket>.json`. Only
`scripts/claim.py` writes these files. Do not edit them by hand: a file that is not a valid
claim, or whose name does not match its repo and ticket, makes every command BLOCKED.

```
{"repo": "owner/name (lower case)", "ticket": "<id>", "paths": ["<repo-relative path>", ...],
 "holder": "<account>@<host>:<session>", "branch": "<name or empty>",
 "taken_at": "<UTC ISO-8601>", "expires_at": "<UTC ISO-8601>"}
```

A path is a file, or a folder that covers everything under it. `.` is the whole
repository. Paths are literal: `*` and `?` are refused, and `[id]` or `(tabs)` are
ordinary characters. Two claims overlap when one path is the same as, or inside, a path of the
other claim. A claim stops counting at `expires_at`. Renew it while you work.

## How a session uses it

1. Before you edit: `python3 scripts/preflight.py --repo <owner/name> --path <p> --holder <you> --branch <yours>`.
   Exit 1 lists the work in the way. Stop and report. Exit 2 is BLOCKED. Preflight reads
   branches from its own clone in `$FOUNDRY_OVERLAY/state/mirrors/`, never from your checkout.
   Do not edit that folder.
2. Take the claim: `python3 scripts/claim.py take --repo <owner/name> --ticket <id> --path <p> --holder <you>`.
   Exit 1 means someone took the paths after the preflight. Stop and report.
3. Renew it at least every few hours: `claim.py renew ...`.
4. Release it when the work merges or stops: `claim.py release ...`.

`holder` names one session, not one account. Two sessions of one account are two holders.
Claims cover agents only. People who do not take claims show up in preflight through
their open pull requests and pushed branches.

## What the checks trust

The overlay folder is factory machinery (core rule 5). `state/claims/` and
`state/mirrors/` are protected paths: only `claim.py` and `preflight.py` write them.
The scripts still refuse what they can see is wrong (a claim file that does not parse or
whose name does not match, a clone with grafts, alternates, extra config keys, symbolic
branch refs or another git directory), and git runs on the clone with no user config,
replace objects, hooks, commit-graph or automatic maintenance. They do not defend against
someone who edits those folders by hand with intent: such an edit is a breach of the
protected paths, found by review, not by these scripts.
