# Offline operation and reconciliation

The coordinator needs an explicit owner decision, one writer for the entire outage and
a trusted local snapshot. Fencing the other host is an operational prerequisite. A stale
snapshot cannot detect a second writer. Repository gates and GitHub access still apply.
Do not use this workflow to bypass a failed check or grant additional permissions.

## Open a private workspace

Set FOUNDRY_OVERLAY to a new absolute path with an existing private parent outside Git.
Use one scope per repository and ticket, up to 72 hours. The decision ID refers to an
actual approval held by the coordinator. A string alone cannot establish that approval.

    python3 scripts/offline.py init --source /trusted/snapshot --decision D1 --hours 8 --scope org/app#T1
    python3 scripts/offline.py status

The snapshot needs protected-paths.json, state/claims and reviews/reviews.jsonl.
The kit copies active claims for conflict checks and freezes the old review history as a
comparison baseline. New reviews start in a separate empty log. Recheck pending requests
for changes and round counts on GitHub. Do not start an already active ticket. Use the
existing preflight, claim, review_log and gate commands. Check expiry before every action.
New claim leases and renewals cannot exceed the window. Expiry does not prevent release,
status or sync. The coordinator owns enforcement outside these commands.

## Queue before releasing

    python3 scripts/offline.py queue --repo org/app --ticket T1 --holder me@mac:1 --event verified --sha FULL_SHA
    python3 scripts/offline.py sync --host primary

Use start, verified, blocked, merged, continuity or decision. Pass --ref with a safe
record ID for a decision or continuity note. Use repository-safe branch and path names.
Only send safe metadata. Full reviews, private narrative and the original decision remain
local. Each queue entry snapshots scope, review outcomes and comparison hashes. Keep the
claim active through queueing. No worker writes a shared log.

## Reconnect

Invoke sync at the next coordinator check. No timer or background service is installed.
The SSH destination must be a trusted host alias with the same kit installed and a
~/.local/bin/foundry wrapper mapping offline receive to scripts/offline.py receive
with its own authoritative overlay. For a disposable pair or mounted authority use
--target /path/to/authority instead. Use only one designated authority per outage.

The receiver validates the envelope and compares policy, active claims and the ordered
history for the branch or revision while holding the standard locks. Even a later verdict
on the same revision is a conflict. Unrelated reviews do not block staging. An intact
matching record goes only to state/offline-inbox under its canonical SHA-256 digest.
Replays cannot replace it. The queue remains intact across lost acknowledgements.
Status reports the last local staging receipts. Sync rechecks even acknowledged records.
A conflict is reported by sync and must be resolved before resuming work. A receipt
proves staging only. Revalidate live state before acting. Never feed inbox JSON to gates.

Exit 0 means the requested operation succeeded. Exit 1 means refused or conflicts.
Exit 2 means blocked, including unavailable transport or unreadable authority state.
After an interrupted sync retry the same command. No live record is imported.

## Operating limits

Use a private, single-writer parent outside a checkout and a filesystem with hard links
and directory fsync. These are operator prerequisites. Always pass --branch when claiming.
A record requires the same simple branch naming convention as the review log. Sequence
numbers follow first enqueue order within an outage. Transport order is immaterial.
Identical events are retries. Supply a distinct --ref to record a repeated observation.
The receiver may create empty standard claim and review lock files. It writes substantive
data only to the inbox. The internal receive command returns conflicts in its JSON reply
with transport success. The caller's sync command reports exit 1 for those conflicts.
A malformed reply or failed remote command blocks the batch. Correct the issue and retry.
