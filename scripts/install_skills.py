#!/usr/bin/env python3
"""install-skills: idempotently symlink agent-foundry skills across AI tools.

  install_skills.py [--target claude|codex|cursor|antigravity|hermes|opencode|all]
                    [--dest DIR] [--dry-run] [--uninstall]

Never overwrites a user-owned real directory or file (prints SKIPPED).
Uninstall removes only symlinks pointing inside this agent-foundry repository.
Exit 0 done. Exit 1 REFUSED. Exit 2 BLOCKED.
"""
import argparse
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKILLS_DIR = ROOT / "skills"

TARGETS = {
    "claude": pathlib.Path.home() / ".claude" / "skills",
    "codex": pathlib.Path.home() / ".codex" / "skills",
    "cursor": pathlib.Path.home() / ".cursor" / "skills",
    "hermes": pathlib.Path(os.environ.get("HERMES_HOME") or pathlib.Path.home() / ".hermes").expanduser().resolve() / "skills",
    "opencode": pathlib.Path.home() / ".config" / "opencode" / "skills",
    "antigravity": pathlib.Path.home() / ".gemini" / "config" / "skills",
}


def skill_folders(skills_root=SKILLS_DIR):
    if not skills_root.is_dir():
        raise FileNotFoundError(f"skills dir missing: {skills_root}")
    return sorted(
        p for p in skills_root.iterdir()
        if p.is_dir() and not p.name.startswith(".") and (p / "SKILL.md").is_file()
    )


def points_into_repo(link_path, repo_root):
    try:
        resolved = link_path.resolve(strict=False)
        return resolved == repo_root.resolve() or repo_root.resolve() in resolved.parents
    except OSError:
        return False


def sync_target(name, dest_dir, skills, repo_root, dry_run=False, uninstall=False, out=sys.stdout):
    if not dry_run and not uninstall:
        dest_dir.mkdir(parents=True, exist_ok=True)
    counts = {"linked": 0, "updated": 0, "skipped": 0, "removed": 0, "unchanged": 0}

    if uninstall:
        if not dest_dir.is_dir():
            print(f"install-skills: [{name}] missing {dest_dir} (nothing to remove)", file=out)
            return counts
        for entry in sorted(dest_dir.iterdir()):
            if entry.is_symlink() and points_into_repo(entry, repo_root):
                if dry_run:
                    print(f"install-skills: [{name}] DRY-RUN unlink {entry}", file=out)
                else:
                    entry.unlink()
                    print(f"install-skills: [{name}] removed {entry.name}", file=out)
                counts["removed"] += 1
        return counts

    for src in skills:
        dest = dest_dir / src.name
        if dest.is_symlink():
            if dest.resolve(strict=False) == src.resolve():
                counts["unchanged"] += 1
                continue
            if not points_into_repo(dest, repo_root):
                print(f"install-skills: [{name}] SKIPPED (external symlink) {dest}", file=out)
                counts["skipped"] += 1
                continue
            if not dry_run:
                dest.unlink()
                dest.symlink_to(src)
            print(f"install-skills: [{name}] updated {src.name}", file=out)
            counts["updated"] += 1
        elif dest.exists():
            print(f"install-skills: [{name}] SKIPPED (user-owned) {dest}", file=out)
            counts["skipped"] += 1
        else:
            if not dry_run:
                dest.symlink_to(src)
            print(f"install-skills: [{name}] linked {src.name}", file=out)
            counts["linked"] += 1

    print(
        f"install-skills: [{name}] linked={counts['linked']} updated={counts['updated']} "
        f"unchanged={counts['unchanged']} skipped={counts['skipped']}",
        file=out,
    )
    return counts


def parser():
    p = argparse.ArgumentParser(description="Symlink agent-foundry skills into tool directories.")
    p.add_argument("--target", default="all", choices=(*TARGETS, "all"))
    p.add_argument("--dest", help="Override target directory (useful for tests or custom roots)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--uninstall", action="store_true")
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        skills = skill_folders()
        if a.dest:
            targets = [("custom", pathlib.Path(a.dest))]
        elif a.target == "all":
            targets = list(TARGETS.items())
        else:
            targets = [(a.target, TARGETS[a.target])]
        for name, dest in targets:
            sync_target(name, dest, skills, ROOT, dry_run=a.dry_run, uninstall=a.uninstall, out=out)
        out.flush()
        return 0
    except OSError as exc:
        print(f"install-skills: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"install-skills: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
