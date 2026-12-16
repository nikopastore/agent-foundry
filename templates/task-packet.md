# Task packet: <ticket id>

The worker receives this file and nothing else.

- **Ticket:** <id> · <title> · tier <T0-T3> · <product>
- **Target:** <repository> · base <sha> · worktree <path> · branch <name>
- **Change:** <what to build, in the words of the acceptance criteria>
- **Decisions already made:** <choices the worker must not reopen>
- **Do not change:** <interfaces, files, migrations, other tickets' scope>
- **Files in scope:** <the set this worker owns; anything else is a stop>
- **Execution note:** <use a deterministic script/codemod for repetitive edits across >5 files>
- **Acceptance:**
  - <criterion> · test: <test id>
- **Acceptance file:** <path> (`schemas/acceptance.md`) · change only `state` and `evidence`
- **Verify:** `<exact command>` · a pass prints: <what>
- **State file:** <path> (`schemas/state.md`) · write it after each acceptance item
- **Budget:** CI rounds 2 · wall time <n> · spend cap <n>
- **Stop and report when:** scope grows · a gate fails that you cannot fix · a prompt appears
- **Report:** changed files · commands and results · VERIFIED · NOT CHECKED
- **Reviewer:** <who> · lenses: <which>
- **Journey evidence (user flows):** <independent plan, expected observations and receipt path per schemas/evidence.md>
