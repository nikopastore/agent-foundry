#!/usr/bin/env python3
"""foundry-gate: the check a merge script and a push script run before they act.

  foundry_gate.py merge --repo OWNER/NAME --sha <40 hex head>
                        [--repo-dir DIR --base REF [--branch B] [--pr N]]
                        [--acceptance FILE] [--tier T0|T1|T2|T3] [--owner-approved ID]
  foundry_gate.py push  --repo OWNER/NAME --sha <40 hex head> --branch B
                        --repo-dir DIR --base REF [--allow PATH ...]
                        [--tier T0|T1|T2|T3] [--allow-protected ID]

merge: PASS only when the last review-log line written for the head commit is `approve`
or `owner-accepted` (schemas/review-log.md). Lines count in the order they were written,
never by their `at` time. When no line names the head and --repo-dir and --base are given,
a reviewed commit R also speaks for the head when the head is R plus merges of --base and
nothing else: walking back from the head along first parents ends on R, and every step is a
two-parent merge whose second parent is already on --base and whose tree is exactly what
git makes from its parents with no conflict and no hand edit. Any other commit after R, a
merge of anything that is not on --base, or a merge resolved by hand, is a change after
review: REFUSED. With --branch or --pr, only lines that name that branch or pull request
are tried.

push: PASS only when a live claim for --branch (and --holder, when given) covers every file
the head changes from its merge base with --base, and no other holder's live claim overlaps
those files. `--allow PATH` accepts one changed file outside the claim, also when another
holder claims it; each one is printed. A head that changes no file is REFUSED: the base is
wrong.

--base is a full ref name (refs/remotes/origin/main) or a full commit id, never a short
name or an expression: a tag called `main` or `origin/main` would win over the branch. The
ref must exist under exactly that name. The gates resolve it once and use that commit.

Known limit: the log does not say which base the reviewer compared against. A reviewed
commit that sits on top of another unmerged branch and undoes part of it shows the reviewer
nothing for those lines; when that other branch later lands on the base, the head still
passes. Review such a stack again after its lower branch merges.

Give --repo-dir a checkout the author's session cannot write, such as the merge script's
own clone. The gates run git without user or system config, replace objects or inherited
GIT_ variables, but they trust the objects and the config inside that checkout.

Both read $FOUNDRY_OVERLAY and write nothing but a lock file in the claim folder. Trial
merges go to a temporary object folder, never into the checkout. Exit 0 PASS. Exit 1 REFUSED: do not merge or
push. Exit 2 BLOCKED: the check could not run, which is never a pass.
"""
import argparse
import functools
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import acceptance  # noqa: E402
import claim  # noqa: E402
import review_log  # noqa: E402
from claim import Blocked, Refused  # noqa: E402

SHA = re.compile(r"[0-9a-f]{40}")
REF = re.compile(r"refs/[A-Za-z0-9._/-]+")
TIERS = ("T0", "T1", "T2", "T3")
GIT_TIMEOUT = 120
MAX_MERGES = 200  # Merges of the base a head may add after its review.


@functools.lru_cache(maxsize=256)
def _glob_regex(pattern):
    pat = claim.file_key(pattern.strip())
    if not pat:
        return None
    parts = ["^"]
    i, n = 0, len(pat)
    while i < n:
        if pat.startswith("**/", i):
            parts.append("(?:.+/)?")
            i += 3
        elif pat[i:i + 2] == "**":
            parts.append(".*")
            i += 2
        elif pat[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(pat[i]))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def match_glob(path, pattern):
    """True when normalized repo-relative `path` matches `pattern` (supports **, *, ?)."""
    rx = _glob_regex(pattern)
    return bool(rx and rx.match(claim.file_key(path)))


def load_protected_policy():
    """Load $FOUNDRY_OVERLAY/protected-paths.json if present; empty lists when absent."""
    overlay = os.environ.get("FOUNDRY_OVERLAY")
    if not overlay:
        return {"protected": [], "protectedAbsolute": [], "tier3": []}
    path = pathlib.Path(overlay) / "protected-paths.json"
    if not path.exists():
        return {"protected": [], "protectedAbsolute": [], "tier3": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Blocked(f"cannot read {path}: {exc}")
    if not isinstance(data, dict):
        raise Blocked(f"{path} must be a JSON object")
    out = {}
    for key in ("protected", "protectedAbsolute", "tier3"):
        val = data.get(key, [])
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            raise Blocked(f"{path} key {key!r} must be a list of strings")
        out[key] = val
    return out


def git_code(repo_dir, *args, extra_env=None):
    """Run git in repo_dir with no user or system config, no replace objects and no inherited
    GIT_ variable. Return (exit code, stdout bytes)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
               GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    env.update(extra_env or {})
    try:
        done = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-c", "diff.ignoreSubmodules=none",
             "-c", "core.fsmonitor=false", *args], cwd=repo_dir, env=env,
            stdin=subprocess.DEVNULL, capture_output=True, timeout=GIT_TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Blocked(f"git {args[0]} did not run: {exc}")
    return done.returncode, done.stdout


def git(repo_dir, *args):
    """Return git's stdout bytes, or None when it did not exit 0."""
    code, out = git_code(repo_dir, *args)
    return out if code == 0 else None


def repo_dir_of(raw):
    folder = pathlib.Path(raw)
    if not folder.is_dir() or git(folder, "rev-parse", "--git-dir") is None:
        raise Blocked(f"not a git checkout: {raw}")
    return folder


def merge_base(repo_dir, base, sha):
    out = git(repo_dir, "merge-base", base, sha)
    return out.decode().strip() if out and out.strip() else None


def resolve_base(repo_dir, base):
    """Return the commit id of --base. Only a full ref name or a full commit id is taken."""
    if SHA.fullmatch(base):
        found = base
    elif REF.fullmatch(base) and ".." not in base and "//" not in base and not base.endswith(("/", ".")):
        # show-ref --verify takes the exact ref only. It never tries refs/tags/<name> and the like.
        out = git(repo_dir, "show-ref", "--verify", "--hash", "--end-of-options", base)
        if not out or not SHA.fullmatch(out.decode().strip()):
            raise Blocked(f"the ref {base} does not exist in {repo_dir}")
        found = out.decode().strip()
    else:
        raise Refused(f"--base must be a full ref name (refs/...) or a full commit id: {base!r}")
    out = git(repo_dir, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{found}^{{commit}}")
    if not out or not SHA.fullmatch(out.decode().strip()):
        raise Blocked(f"cannot read the base {base} in {repo_dir}")
    return out.decode().strip()


def trial_merge(repo_dir, first, second):
    """Return (exit code, tree id) of git's own merge of two commits. New objects go to a
    temporary folder, so the checkout is not written."""
    store = git(repo_dir, "rev-parse", "--path-format=absolute", "--git-path", "objects")
    if not store or not store.strip():
        raise Blocked(f"cannot find the object folder of {repo_dir}")
    with tempfile.TemporaryDirectory(prefix="foundry-gate-") as scratch:
        code, made = git_code(repo_dir, "merge-tree", "--write-tree", "--no-messages", first, second,
                              extra_env={"GIT_OBJECT_DIRECTORY": scratch,
                                         "GIT_ALTERNATE_OBJECT_DIRECTORIES": store.decode().strip()})
    tree = (made.decode("utf-8", "replace").split() or [""])[0]
    if code not in (0, 1) or not SHA.fullmatch(tree):
        raise Blocked(f"git cannot merge {first[:12]} and {second[:12]} for the check")
    return code, tree


def has_commit(repo_dir, sha):
    return git(repo_dir, "cat-file", "-e", f"{sha}^{{commit}}") is not None


def is_ancestor(repo_dir, old, new):
    code, _ = git_code(repo_dir, "merge-base", "--is-ancestor", old, new)
    if code not in (0, 1):
        raise Blocked(f"git cannot compare {old[:12]} and {new[:12]}")
    return code == 0


def only_base_merges(repo_dir, base, reviewed, head):
    """True when `head` is `reviewed` plus clean merges of commits on `base`, and nothing else.

    Walk back from the head along first parents. Every step must be a merge with two parents
    whose second parent is already on `base` and whose tree is exactly what git makes from the
    two parents with no conflict. The walk must end on `reviewed`."""
    if not has_commit(repo_dir, reviewed) or not is_ancestor(repo_dir, reviewed, head):
        return False
    current = head
    for _ in range(MAX_MERGES):
        if current == reviewed:
            return True
        line = git(repo_dir, "rev-list", "--parents", "-n", "1", current)
        if line is None:
            raise Blocked(f"cannot read commit {current[:12]}")
        commit, *parents = line.decode().split()
        if commit != current or len(parents) != 2:
            return False  # An ordinary commit after review, or a merge of three or more.
        first, second = parents
        if not is_ancestor(repo_dir, second, base):
            return False  # It merged something that is not on the base.
        code, made = trial_merge(repo_dir, first, second)
        if code == 1:
            return False  # The merge had a conflict, so its result was made by hand.
        tree = git(repo_dir, "rev-parse", "--verify", "--quiet", f"{current}^{{tree}}")
        if tree is None:
            raise Blocked(f"git cannot read the merge {current[:12]}")
        if made != tree.decode().strip():
            return False  # The merge result was edited by hand.
        current = first
    return False


def changed_files(folder, base_sha, head_sha):
    root = merge_base(folder, base_sha, head_sha)
    if not root:
        raise Blocked(f"no merge base for {head_sha[:12]} and {base_sha[:12]}")
    listing = git(folder, "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", "--no-textconv",
                  "--ignore-submodules=none", root, head_sha)
    if listing is None:
        raise Blocked(f"cannot list the files {head_sha[:12]} changes")
    return sorted({claim.file_key(n) for n in listing.decode("utf-8", "surrogateescape").split("\0") if n})


def cmd_merge(a, out):
    rows, bad = review_log.read_minimal(review_log.log_path())
    if bad:
        raise Blocked("the review log has lines that cannot be read: " + "; ".join(bad[:5]))
    repo = claim.norm_repo(a.repo)
    mine = [r for r in rows if r["_repo"] == repo]
    # A short commit id in an older line can refuse the head, never pass it.
    exact = [r for r in mine if r["_sha"] == a.sha
             or (len(r["_sha"]) < 40 and a.sha.startswith(r["_sha"]) and r["outcome"] not in review_log.PASSING)]
    how = "the head commit"
    folder = None
    base = None
    if a.repo_dir and a.base:
        folder = repo_dir_of(a.repo_dir)
        base = resolve_base(folder, a.base)
        if not has_commit(folder, a.sha):
            raise Blocked(f"cannot read {a.sha[:12]} in {a.repo_dir}")
    if not exact and folder and base:
        seen = {}
        for r in mine:
            if (a.branch or a.pr) and not ((a.branch and r.get("branch") == a.branch)
                                           or (a.pr and r.get("pr") == a.pr)):
                continue
            if r["_sha"] not in seen:
                seen[r["_sha"]] = only_base_merges(folder, base, r["_sha"], a.sha)
            if seen[r["_sha"]]:
                exact.append(r)
        how = "a reviewed commit that the head only merged the base into"
    if not exact:
        print(f"foundry-gate: REFUSED merge {a.repo} {a.sha[:12]}: no review line for this commit",
              file=out)
        out.flush()
        return 1
    latest = max(exact, key=lambda r: r["_n"])
    word = (f"{latest['outcome']} on {how} ({latest['_sha'][:12]}, line {latest['_n']}, "
            f"round {latest.get('round')})")
    if latest["outcome"] not in review_log.PASSING:
        print(f"foundry-gate: REFUSED merge {a.repo} {a.sha[:12]}: the latest review is {word}", file=out)
        out.flush()
        return 1
    rnd = latest.get("round")
    if (isinstance(rnd, int) and not isinstance(rnd, bool)
            and rnd > review_log.MAX_REVIEW_ROUNDS
            and latest["outcome"] != "owner-accepted"
            and not a.owner_approved
            and not latest.get("owner_approved")):
        print(f"foundry-gate: REFUSED merge {a.repo} {a.sha[:12]}: round {rnd} exceeds max review "
              f"rounds ({review_log.MAX_REVIEW_ROUNDS}); requires --owner-approved <decision-id> "
              "or owner-accepted", file=out)
        out.flush()
        return 1
    if a.acceptance:
        try:
            acc = acceptance.load(a.acceptance)
        except acceptance.Invalid as exc:
            raise Blocked(f"acceptance file invalid: {exc}")
        still_open = [i for i in acc["items"] if i["state"] == "open"]
        if still_open:
            for item in still_open[:20]:
                print(f"foundry-gate: OPEN ACCEPTANCE {item['id']}: {item['criterion']}", file=out)
            print(f"foundry-gate: REFUSED merge {a.repo} {a.sha[:12]}: {len(still_open)} open acceptance items",
                  file=out)
            out.flush()
            return 1
    tier = a.tier or latest.get("tier")
    policy = load_protected_policy()
    if folder and base and (policy["tier3"] or policy["protected"]):
        files = changed_files(folder, base, a.sha)
        prot_hits = [f for f in files if any(match_glob(f, p) for p in policy["protected"])]
        if prot_hits and not (latest["outcome"] == "owner-accepted" or a.owner_approved):
            for f in prot_hits[:20]:
                print(f"foundry-gate: PROTECTED {f}", file=out)
            print(f"foundry-gate: REFUSED merge {a.repo} {a.sha[:12]}: touches protected paths; "
                  "needs --owner-approved <decision-id> or owner-accepted", file=out)
            out.flush()
            return 1
        if any(match_glob(f, p) for f in files for p in policy["tier3"]):
            tier = "T3"
    if tier == "T3" and not (latest["outcome"] == "owner-accepted" or a.owner_approved):
        print(f"foundry-gate: REFUSED merge {a.repo} {a.sha[:12]}: T3 requires --owner-approved "
              "<decision-id> or owner-accepted review", file=out)
        out.flush()
        return 1
    print(f"foundry-gate: PASS merge {a.repo} {a.sha[:12]}: {word}", file=out)
    out.flush()
    return 0


def cmd_push(a, out):
    if not a.branch.strip():
        raise Refused("--branch is empty")
    folder = repo_dir_of(a.repo_dir)
    base = resolve_base(folder, a.base)
    files = changed_files(folder, base, a.sha)
    if not files:
        print(f"foundry-gate: REFUSED push {a.repo} {a.branch} {a.sha[:12]}: no file differs from {a.base}; "
              "check the base", file=out)
        out.flush()
        return 1
    allowed = sorted({claim.norm_path(p) for p in a.allow or []})
    repo = claim.norm_repo(a.repo)
    moment = claim.now()
    claims_folder = claim.claims_dir()
    with claim.Lock(claims_folder):
        claims = claim.load_all(claims_folder)
    live = [c for c in claims if c["repo"] == repo and c["_expires"] > moment]
    own = [c for c in live if c["branch"] == a.branch and (not a.holder or c["holder"] == a.holder)]
    if not own:
        print(f"foundry-gate: REFUSED push {a.repo} {a.branch}: no live claim names this branch", file=out)
        out.flush()
        return 1
    own_paths = [p for c in own for p in c["paths"]]
    outside = [f for f in files if f not in allowed and not any(claim.overlaps(f, p) for p in own_paths)]
    holders = {c["holder"] for c in own}
    others = [c for c in live if c["holder"] not in holders]
    clash = [(c, f) for c in others for f in files
             if f not in allowed and any(claim.overlaps(f, p) for p in c["paths"])]
    policy = load_protected_policy()
    prot_hits = ([] if a.allow_protected else
                 [f for f in files if f not in allowed and any(match_glob(f, p) for p in policy["protected"])])
    t3_hits = ([f for f in files if any(match_glob(f, p) for p in policy["tier3"])]
               if a.tier in ("T0", "T1", "T2") else [])
    code = 0
    for f in outside[:50]:
        print(f"foundry-gate: OUTSIDE CLAIM {f}", file=out)
    if len(outside) > 50:
        print(f"foundry-gate: ... and {len(outside) - 50} more outside the claim", file=out)
    for c, f in clash[:50]:
        print(f"foundry-gate: CONFLICT {f} is in {c['ticket']} held by {c['holder']}", file=out)
    for f in prot_hits[:50]:
        print(f"foundry-gate: PROTECTED {f}", file=out)
    for f in t3_hits[:50]:
        print(f"foundry-gate: TIER3 {f} requires tier escalation to T3", file=out)
    for p in allowed:
        if p in files:
            print(f"foundry-gate: allowed outside the claim: {p}", file=out)
    if outside or clash or prot_hits or t3_hits:
        print(f"foundry-gate: REFUSED push {a.repo} {a.branch} {a.sha[:12]}: {len(outside)} files outside "
              f"the claim, {len(clash)} in another holder's claim, {len(prot_hits)} protected, "
              f"{len(t3_hits)} tier3", file=out)
        code = 1
    else:
        tickets = ", ".join(sorted(c["ticket"] for c in own))
        print(f"foundry-gate: PASS push {a.repo} {a.branch} {a.sha[:12]}: {len(files)} files inside {tickets}",
              file=out)
    out.flush()
    return code


def parser():
    p = argparse.ArgumentParser(description="Gate for merge and push scripts.")
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("merge")
    m.add_argument("--repo", required=True)
    m.add_argument("--sha", required=True)
    m.add_argument("--repo-dir")
    m.add_argument("--base")
    m.add_argument("--branch")
    m.add_argument("--pr", type=int)
    m.add_argument("--acceptance")
    m.add_argument("--tier", choices=TIERS)
    m.add_argument("--owner-approved")
    u = sub.add_parser("push")
    u.add_argument("--repo", required=True)
    u.add_argument("--sha", required=True)
    u.add_argument("--branch", required=True)
    u.add_argument("--repo-dir", required=True)
    u.add_argument("--base", required=True)
    u.add_argument("--holder", help="count only this holder's claims as the branch's own")
    u.add_argument("--allow", action="append")
    u.add_argument("--tier", choices=TIERS)
    u.add_argument("--allow-protected")
    return p


COMMANDS = {"merge": cmd_merge, "push": cmd_push}


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit:  # Help and bad arguments are never a pass.
        return 2
    try:
        if not SHA.fullmatch(a.sha):
            raise Refused(f"--sha must be the full 40-character commit id, lower case: {a.sha!r}")
        if bool(getattr(a, "repo_dir", None)) != bool(getattr(a, "base", None)):
            raise Refused("--repo-dir and --base go together")
        for flag in ("owner_approved", "allow_protected"):
            val = getattr(a, flag, None)
            if val is not None and not val.strip():
                raise Refused(f"--{flag.replace('_', '-')} cannot be empty")
        return COMMANDS[a.cmd](a, out)
    except Refused as exc:
        print(f"foundry-gate: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"foundry-gate: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except (Exception, KeyboardInterrupt) as exc:  # Unexpected: BLOCKED, never a traceback.
        print(f"foundry-gate: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


def run_main():
    """Run main. Output that cannot be written is BLOCKED, never a pass."""
    if sys.stdout is None:  # Started with stdout closed.
        print("foundry-gate: BLOCKED: stdout is closed", file=sys.stderr)
        return 2
    code = main()
    try:
        sys.stdout.flush()
    except (OSError, ValueError, AttributeError):
        code = 2
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError, AttributeError):
            pass
    return code


if __name__ == "__main__":
    sys.exit(run_main())
