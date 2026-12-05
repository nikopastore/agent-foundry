# Upstream: pstack `no-comments`

`SKILL.md` here and `agents/comment-cutter.md` are a rewrite in this kit's words. They are not
copies. The idea and the keep list come from the files below. `UPSTREAM-LICENSE` is the
upstream licence, kept because the keep list follows the upstream list closely.

| Field | Value |
|---|---|
| Repository | `github.com/cursor/plugins`, plugin `pstack` 0.15.49 |
| Author | Lauren Tan (`poteto`) |
| Licence | MIT, `pstack/LICENSE` (copy: `UPSTREAM-LICENSE`) |
| Files read | `pstack/skills/no-comments/SKILL.md` (blob `1789564`), `pstack/agents/comment-sicko.md` (blob `14c2402`) |
| Last upstream change | commit `2f87c85`, 2026-11-16 |
| Read on | 2026-11-30, on the owner's request to adopt the skill |

SHA-256 of the upstream files when read:

```
054a46f2662c725add02d9e0440d8dcb4351f3bd0afcf797acc22a501b527b54  pstack/skills/no-comments/SKILL.md
0fb37221ab2a9159714d38f1528898e82b9758b5750f244bbe2e575bb593a1de  pstack/agents/comment-sicko.md
bc957ca6bee02792566a1a028d105e02e247c6e77cf057061674273da77b200e  pstack/LICENSE
```

## What this kit changes, and why

| Upstream | Here | Reason |
|---|---|---|
| Scope is the whole diff | Only comment lines the branch adds | Comments on the base belong to other authors. Core rule 4 and the owner's rule on other people's lines |
| Deletes a suppression that guards a real bug | Never deletes a directive. Reports a flag | Removing a suppression changes the lint or type result. The cut must not change behaviour |
| Fixes flagged code in the same run | Lists flags. Fixes go in their own ticket or commit | One commit with one purpose. A comment-only commit can be checked by script |
| Deletes a constraint comment when no check is approved | Keeps it until the owner approves a check | A deleted constraint with no check loses the constraint |
| Persona voice, `/why` and `/architect` skills | Plain rules. No sibling skills | This kit has no such skills. Agents load little |
| Trusts the agent's report | `scripts/comment_only.py check` fails known problems, and the owner reads every cut before push | A script catches the known faults. No script here proves a cut yet, so a person reads it |

## Known limits of the check

- `check` reads only TypeScript, JavaScript and Python files. A change to any other file fails,
  so the owner cuts those comments by hand.
- Comments are located by the TypeScript compiler and by Python's tokenizer. TypeScript and
  JavaScript are also printed and compiled with comments removed; Python tokens and f-string
  sources are compared. A tool directive, a licence line or a mode change is invisible to those
  comparisons, so the script checks them separately: a directive list, and a mode and binary
  check on every file.
- The directive list is a list. A tool directive it does not name can be cut. Two review rounds
  also found cuts that change which line a directive covers, source-map and pragma comments,
  git attributes such as `ident`, and Python files with CRLF line ends or a byte order mark
  that still met every rule. So `check` never passes a cut: its best result is REVIEW, and the
  owner reads the cut before push.
- `added` (the CI gate) and `list` read TypeScript and JavaScript with the TypeScript package
  and Python with Python's tokenizer. Git settings and `.gitattributes` do not change what they
  read. Without a TypeScript package, and for a Python file the tokenizer rejects, they use the
  built-in scanner, which can miss a comment. A file with a NUL byte (also UTF-16) is skipped.
  A Python file that declares another encoding than UTF-8 is BLOCKED.
- Scope is matched by comment text, per file. A comment whose words a base comment of a changed
  file already has is out of scope, also when it is the pull request's own copy. A comment
  moved out of a file type the check does not read, joined with another, or changed by one
  sign can still look new. The owner's read catches those.
