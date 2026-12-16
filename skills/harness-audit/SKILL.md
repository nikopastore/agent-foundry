---
name: harness-audit
description: Propose which rules, skill steps, prompts and workarounds the kit can delete, so it does not only grow. Use on the schedule the owner sets, and after the factory adopts a new model family.
---
# Harness audit

Every mistake adds to the kit. This audit finds what no longer earns its place. It proposes.
It changes nothing in the kit or the overlay. Steps marked [script] have no kit script yet.
Do them by hand. Steps marked [owner] wait for the owner.

## When and who

- Run it on the schedule the owner sets, and after the factory adopts a new model family.
- The auditor is an agent from another model family than the authors of the rules it marks.
  An author keeps its own text. Read each rule's author family from the commit history.
- A rule by the auditor's family, or by an unknown family, gets no mark. List it for a run by
  another family.

## Inputs

- The core file, the tiers file, every skill, agent and template in the kit. Leave out
  vendored files.
- The overlay's rule files, its review log in `reviews/`, and the review reports themselves.
- The postmortems and incident tickets, from the tracker the overlay names, and the tests.
- The golden tasks in the overlay, for step 4.

## Steps

1. **List** each rule and each skill step, with its file and line.
2. **Find its use.** Read each review report, postmortem and incident ticket for the period. A
   search for the rule's name is not a read. Search the other sources. Record each hit with its
   link. Record each source that is missing or that you cannot read.
3. **Mark** each rule keep, merge or delete. Give the evidence for each mark:
   - Delete: its retirement condition is now met. Name the condition and the proof.
   - Delete: no review report, postmortem, incident ticket or test relies on it or cites it.
     No review-log line names it as a lens (the log holds only lens names and counts). Name the
     period and the records you read. If any was only searched or not read, mark NOT CHECKED.
   - Merge: two rules say the same thing. Name both and the one text that replaces them.
   - Delete: it is a workaround for a model limit, and step 4 shows the limit is gone.
   - Keep: name the hit that shows it still does work. A mark with no evidence is keep.
4. **[script] Retest each workaround** on the golden tasks, with the rule and without it. Use
   scratch copies of the kit and the overlay, with `FOUNDRY_OVERLAY` set to the overlay copy.
   Never commit or copy back. Never retest a rule in the machinery that grades agents (core
   rule 5). Mark delete only when the result without the rule is the same or better. A golden
   task that cannot run is BLOCKED, and the rule stays. Use scripts/calibrate.py for paired trials (schemas/evidence.md).
5. **Size budgets.** List each file with its line count and cap. A skill has a cap of 60
   lines and an agent 40. A file over its cap is a finding. A file at its cap takes a new rule
   only when one rule leaves.
6. **Propose** one change: one diff and a table of rule, file and line, mark, evidence.
7. **[owner]** The owner accepts or rejects each row. A `/feature` ticket makes the accepted edits.
8. **Log the run.** Give the coordinator one JSON line with the keys `at` (UTC ISO-8601),
   `auditor_family`, `files_read`, `keep`, `merge`, `delete` (counts) and `proposal` (a link).
   The coordinator writes it to the owner's record store.

## Limits

- The audit writes only the proposal and the log line.
- A rule in the machinery that grades agents (core rule 5) goes to the owner as a separate
  question. It never goes in the diff.
- Never weaken a check to make a file shorter. A merge keeps the stricter text.
