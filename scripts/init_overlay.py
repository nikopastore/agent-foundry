#!/usr/bin/env python3
"""Scaffold a private FOUNDRY_OVERLAY directory from overlay.example and print resolved hook settings."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_DIR = REPO_ROOT / "overlay.example"
SETTINGS_EXAMPLE = REPO_ROOT / "hooks" / "settings.example.json"
DETECT_TOOLS = (
    "claude",
    "codex",
    "cursor",
    "opencode",
    "gemini",
    "gh",
    "glab",
    "linear",
    "obsidian",
    "tmux",
    "git",
    "python3",
    "node",
    "pnpm",
)


def detect_environment() -> dict[str, object]:
    """Detect available coding CLIs, trackers, and home skill directories."""
    tools = {name: shutil.which(name) for name in DETECT_TOOLS}
    home = Path.home()
    skill_dirs = {
        "claude": str(home / ".claude" / "skills"),
        "codex": str(home / ".codex" / "skills"),
        "cursor": str(home / ".cursor" / "skills"),
        "antigravity": str(home / ".gemini" / "config" / "skills"),
    }
    return {
        "repo_root": str(REPO_ROOT),
        "overlay_env": os.environ.get("FOUNDRY_OVERLAY", ""),
        "tools_found": {k: v for k, v in tools.items() if v},
        "tools_missing": [k for k, v in tools.items() if not v],
        "skill_dirs_present": {k: v for k, v in skill_dirs.items() if Path(v).parent.exists()},
    }


def render_hooks_settings(repo_root: Path = REPO_ROOT) -> str:
    """Return hooks/settings.example.json with placeholders replaced by repo_root."""
    raw = SETTINGS_EXAMPLE.read_text(encoding="utf-8")
    resolved = raw.replace("/ABSOLUTE/PATH/TO/agent-foundry", str(repo_root.resolve()))
    parsed = json.loads(resolved)
    return json.dumps(parsed, indent=2) + "\n"


def is_inside_repo(target: Path, repo_root: Path = REPO_ROOT) -> bool:
    """Return True if target resolves inside repo_root."""
    resolved_target = target.resolve()
    resolved_root = repo_root.resolve()
    return resolved_target == resolved_root or resolved_root in resolved_target.parents


def scaffold_overlay(overlay_dir: Path, force: bool = False) -> dict[str, list[str]]:
    """Copy overlay.example/ templates into overlay_dir and ensure state/ and reviews/ exist."""
    if not EXAMPLE_DIR.is_dir():
        raise FileNotFoundError(f"missing overlay.example directory at {EXAMPLE_DIR}")
    if is_inside_repo(overlay_dir):
        raise ValueError(
            f"refusing to scaffold private overlay inside agent-foundry repo: {overlay_dir}"
        )

    overlay_dir.mkdir(parents=True, exist_ok=True)
    for subdir in ("state", "reviews"):
        (overlay_dir / subdir).mkdir(parents=True, exist_ok=True)

    created: list[str] = []
    skipped: list[str] = []
    for src in sorted(EXAMPLE_DIR.rglob("*")):
        rel = src.relative_to(EXAMPLE_DIR)
        dst = overlay_dir / rel
        if src.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and not force:
            skipped.append(str(rel))
            continue
        shutil.copy2(src, dst)
        created.append(str(rel))

    return {"created": created, "skipped": skipped, "overlay": [str(overlay_dir.resolve())]}


def main(argv: list[str] | None = None, stdout=None, stderr=None) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    parser = argparse.ArgumentParser(
        description="Scaffold a private agent-foundry overlay and print resolved hook settings."
    )
    parser.add_argument(
        "--overlay",
        help="Target directory for private overlay (defaults to $FOUNDRY_OVERLAY).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing files in the target overlay directory.",
    )
    parser.add_argument(
        "--print-hooks",
        action="store_true",
        help="Print settings.json snippet with resolved hook and script paths.",
    )
    parser.add_argument(
        "--detect",
        action="store_true",
        help="Print detected coding agent CLIs, tracker CLIs, and skill roots.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON for --detect or scaffold results.",
    )
    args = parser.parse_args(argv)

    if not any((args.overlay, os.environ.get("FOUNDRY_OVERLAY"), args.print_hooks, args.detect)):
        parser.print_help(out)
        return 0

    if args.detect:
        info = detect_environment()
        if args.json:
            out.write(json.dumps(info, indent=2) + "\n")
        else:
            out.write(f"repo_root: {info['repo_root']}\n")
            out.write(f"FOUNDRY_OVERLAY: {info['overlay_env'] or '<unset>'}\n")
            out.write("tools_found: " + ", ".join(sorted(info["tools_found"])) + "\n")
            out.write("skill_dirs_present: " + ", ".join(sorted(info["skill_dirs_present"])) + "\n")

    overlay_arg = args.overlay or os.environ.get("FOUNDRY_OVERLAY", "")
    if args.overlay or (overlay_arg and not args.print_hooks and not args.detect):
        target = Path(overlay_arg).expanduser()
        try:
            result = scaffold_overlay(target, force=args.force)
        except (ValueError, FileNotFoundError) as exc:
            err.write(f"ERROR: {exc}\n")
            return 2
        if args.json:
            out.write(json.dumps(result, indent=2) + "\n")
        else:
            out.write(f"Scaffolded overlay at {result['overlay'][0]}\n")
            out.write(f"  created ({len(result['created'])}): {', '.join(result['created']) or 'none'}\n")
            out.write(f"  skipped ({len(result['skipped'])}): {', '.join(result['skipped']) or 'none'}\n")
            out.write(f"Export in your shell: export FOUNDRY_OVERLAY={result['overlay'][0]}\n")

    if args.print_hooks:
        out.write(render_hooks_settings())

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
