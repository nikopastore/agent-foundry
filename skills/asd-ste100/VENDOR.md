# Vendored: asd-ste100

This folder is a copy of a third-party skill. Do not edit these files here.
To change the skill, take a new upstream version and record it below.

| Field | Value |
|---|---|
| Skill | asd-ste100 (Simplified Technical English) |
| Version | 0.4.0 (from the `version` field in `SKILL.md`) |
| Author | Dustin Yuchen Teng |
| Licence | MIT (`LICENSE`) |
| Copied from | The Claude app skill cache on the MacBook, 2026-11-21 |
| Copied by | Claude, on Niko's instruction "Yes, start pilot" |
| Upstream | Reported as `github.com/danyuchn/asd-ste100-skill`. On 2026-11-22 the GitHub API showed that repository: MIT, created 2026-07-20, last push 2026-11-20. The upstream commit that matches this copy is not identified, so this copy is pinned by the SHA-256 values below, not by a commit |

SHA-256 of each file when copied:

```
c3ce5e692278b6e23e17120bb1813c35b2193a71e6705aa2aea5de6761f65e07  LICENSE
292d0952cefe4f12ae6847b1cac2f7abec804c87763bea90aad3e9bb20ab5456  SKILL.md
ec0af8823fc380793c539b2847c2d87e98a5cde547bc5300fdd7f720be2d99da  examples/before-after.md
38bd04067ba4c36ada2ed9ac8ba75e8b1cf770a16be929320e540c75bdb3c02c  examples/linter-edge-cases.md
38bfeaf928089ba52f52600ab04ba534ac2ef1751a2406fb53a1343f5cd2a183  references/writing-rules.md
17377c8dc3eed6fc9ccca0961779b8d9ad422a469a47dacaa67038c4d054a5e0  scripts/ste-lint.py
```

## How the kit uses it

- Strict mode: text an agent parses. That is `core/`, `agents/`, the workflow skills,
  task packets, acceptance criteria, review findings and reports.
- STE-flavored mode: the README, ADRs and pull request text.
- Not for code, or for marketing or persuasive text.
- `scripts/ste-report.py` runs the linter over the kit's own Markdown. It only reports.
  It checks these SHA-256 values first and stops with BLOCKED on a mismatch.

## Known limits (pilot)

- The linter has no glossary. It flags defined terms such as "the verify command" as
  synonyms of "confirm".
- EARS acceptance lines are usually longer than the 20-word and 25-word caps.
