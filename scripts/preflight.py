#!/usr/bin/env python3
"""Preflight: before you take a claim, look for anyone else in the same files.

  preflight.py (--repo OWNER/NAME | --repo-dir DIR) --path P [--path P ...]
               [--holder H] [--branch B] [--days N]

It reads three sources and lists every overlap with the paths:
  1. Claims in $FOUNDRY_OVERLAY/state/claims/ (other holders only, see claim.py).
  2. Open pull requests on GitHub, through `gh`. This is where work by people
     outside the claim system shows up.
  3. Branches on GitHub with a commit in the last N days (default 14), compared with
     the default branch. Your own --branch is skipped.
It also prints, for information only, commits on the default branch in the last N days
that touch the paths.

The default branch is the one GitHub's HEAD names, read with `git ls-remote --symref`
from the same URL the clone fetches. It is never read from the clone or your checkout.

Branches are read from preflight's own clone, never from your checkout:
$FOUNDRY_OVERLAY/state/mirrors/<owner>/<name>.git, a bare partial clone (no file
contents) that only this script writes. Each run refreshes it from GitHub and checks
it before use. --repo-dir only names the repository, through its origin URL.

Exit codes:
  0  Clear: no overlap found in any source.
  1  Conflict: at least one overlap. Do not take the claim. Report it.
  2  BLOCKED: a source could not be read. Report this as BLOCKED, never as clear.
"""
import argparse
import concurrent.futures
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import claim  # noqa: E402

REMOTE = re.compile(r"^(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                    r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$")
HEADS = "refs/heads/"
REF_MAX = 4096  # Longest default branch name, in bytes, preflight accepts (Linux PATH_MAX).
SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
PR_LIMIT = 200
PR_WORKERS = 8  # gh api calls in parallel; each takes about 2 s.
MIRROR_LOCK_WAIT = 600  # Seconds a second preflight waits for the same owner's clone.
# The only keys the clone's own config may hold (what `git clone --bare --filter` writes).
# Anything else could change what git reads or fetches, so it is BLOCKED.
ALLOWED_CONFIG = {
    "core.repositoryformatversion", "core.filemode", "core.bare", "core.ignorecase",
    "core.precomposeunicode", "core.logallrefupdates", "core.symlinks",
    "remote.origin.url", "remote.origin.promisor", "remote.origin.partialclonefilter",
    "remote.origin.tagopt",
    "extensions.partialclone", "extensions.objectformat", "extensions.refstorage",
}
# For the clone, git reads no user or system config: credentials come from gh directly.
MIRROR_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
CREDENTIAL = ["-c", "credential.helper=", "-c", "credential.https://github.com.helper=!gh auth git-credential"]


class Blocked(Exception):
    pass


def timeout():
    value = float(os.environ.get("PREFLIGHT_TIMEOUT") or "300")
    if not value > 0:
        raise Blocked(f"PREFLIGHT_TIMEOUT must be a positive number, not {value!r}")
    return value


def run(args, cwd, what, extra_env=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    env.update(extra_env or {})
    try:
        done = subprocess.run(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=timeout(), check=False)
    except subprocess.TimeoutExpired:
        raise Blocked(f"{what} timed out after {timeout():g} s")
    except OSError as exc:
        raise Blocked(f"cannot run {what}: {exc}")
    if done.returncode != 0:
        raise Blocked(f"{what} failed: " + done.stderr.decode(errors="replace").strip()[-400:])
    return done.stdout.decode("utf-8", "backslashreplace")


def git(repo_dir, *args, mirror=False):
    # No replace objects and no hooks: the mirror's answers must come from its objects only.
    # No commit-graph (git trusts its parent data unchecked) and no automatic maintenance.
    cmd = ["git", "--no-replace-objects", "-c", "core.fsmonitor=false",
           "-c", f"core.hooksPath={os.devnull}", "-c", "core.commitGraph=false",
           "-c", "gc.auto=0", "-c", "maintenance.auto=false", "-c", "fetch.writeCommitGraph=false"]
    if mirror:
        cmd += CREDENTIAL
    return run(cmd + list(args), repo_dir, "git " + args[0], MIRROR_ENV if mirror else None)


def repo_from_dir(repo_dir):
    # The configured URL, before any insteadOf rewrite: it names the repository.
    url = git(repo_dir, "config", "--get", "remote.origin.url").strip()
    m = REMOTE.match(url)
    if not m:
        raise Blocked(f"origin is not a GitHub repository: {url}")
    return claim.norm_repo(m.group(1))


def github_url(repo):
    return f"https://github.com/{repo}.git"


def mirror(repo):
    """Create or refresh preflight's own clone. Return its path. Hold the lock while used."""
    owner, name = repo.split("/")
    folder = pathlib.Path(claim.claims_dir()).parent / "mirrors" / owner
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.git"
    if not path.exists():
        tmp = pathlib.Path(tempfile.mkdtemp(dir=folder, prefix=f".{name}-"))
        try:
            run(["git", "-c", f"core.hooksPath={os.devnull}", *CREDENTIAL, "clone", "--bare", "--quiet",
                 "--no-tags", "--filter=blob:none", github_url(repo), str(tmp / "m.git")],
                folder, "git clone", MIRROR_ENV)
            os.rename(tmp / "m.git", path)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    check_mirror(path, repo)
    # The URL on the command line, never the remote's configured URLs.
    git(path, "fetch", "--prune", "--no-tags", "--quiet", github_url(repo), "+refs/heads/*:refs/heads/*",
        mirror=True)
    check_mirror(path, repo)
    return path


def check_mirror(path, repo):
    if not (path / "HEAD").is_file():
        raise Blocked(f"mirror is not a git repository: {path}")
    # Git must use this folder itself: a .git file or commondir would send every command,
    # and every file check below, to another repository.
    for redirect in (".git", "commondir", "gitdir"):
        if (path / redirect).exists():
            raise Blocked(f"mirror has {redirect}, which points git at another folder: {path}")
    real = path.resolve()
    for flag in ("--git-dir", "--git-common-dir"):
        where = git(path, "rev-parse", "--path-format=absolute", flag, mirror=True).strip()
        if pathlib.Path(where).resolve() != real:
            raise Blocked(f"mirror {flag} is {where}, not {real}")
    # NUL-separated, exact case: a subsection keeps its case ("remote.ORIGIN.url" is not allowed).
    keys = [k for k in git(path, "config", "--local", "--name-only", "-z", "--list", mirror=True).split("\0") if k]
    bad = sorted({k for k in keys if k not in ALLOWED_CONFIG})
    if bad:
        raise Blocked(f"mirror config has keys preflight does not allow: {', '.join(bad)}")
    urls = git(path, "config", "--local", "--get-all", "remote.origin.url", mirror=True).split()
    if urls != [github_url(repo)]:
        raise Blocked(f"mirror origin is {' '.join(urls)}, not exactly {github_url(repo)}")
    if git(path, "rev-parse", "--is-bare-repository", mirror=True).strip() != "true":
        raise Blocked(f"mirror is not bare: {path}")
    if git(path, "rev-parse", "--is-shallow-repository", mirror=True).strip() != "false":
        raise Blocked(f"mirror is shallow: {path}")
    # Commit-graph files are a cache git trusts without checking. Git runs here with
    # core.commitGraph=false, and preflight also deletes any cache in its own clone.
    for cache in ("objects/info/commit-graph", "objects/info/commit-graphs"):
        target = path / cache
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        elif target.exists() or target.is_symlink():
            target.unlink()
    for extra in ("info/grafts", "objects/info/alternates"):
        if (path / extra).exists():
            raise Blocked(f"mirror has {extra}, which can change history: {path}")


def valid_branch(name):
    """True if refs/heads/<name> passes git check-ref-format, and name is not HEAD or -x
    (check-ref-format --branch refuses those)."""
    if not name or len(name.encode()) > REF_MAX or name == "HEAD" or name.startswith("-"):
        return False
    if any(ord(c) < 0x20 or ord(c) == 0x7f or c in " ~^:?*[\\" for c in name):
        return False
    if ".." in name or "@{" in name or name.endswith("."):
        return False
    parts = name.split("/")
    return all(part and not part.startswith(".") and not part.endswith(".lock") for part in parts)


def default_branch(path, repo, refs):
    """Return the ref GitHub's HEAD points to, from one ls-remote answer that also lists every
    branch. The fetched branches must equal that answer exactly, so the fetch and the default
    come from one state of the remote. Anything else is BLOCKED."""
    url = github_url(repo)
    try:
        # The URL on the command line, with the clone's checked config and gh credentials.
        raw = git(path, "ls-remote", "--symref", url, "HEAD", HEADS + "*", mirror=True)
    except Blocked as exc:
        raise Blocked(f"cannot read the default branch (HEAD) of {url}: {exc}")
    lines = raw.split("\n")  # Not splitlines(): a ref name may hold U+2028 and similar.
    symrefs = [line for line in lines if line.startswith("ref:")]
    head_shas, heads = [], {}
    for line in lines:
        if not line or line.startswith("ref:"):
            continue
        sha, tab, name = line.partition("\t")
        if not tab or not SHA.fullmatch(sha):
            raise Blocked(f"cannot read the default branch of {url}: bad ls-remote line {line[:300]!r}")
        if name == "HEAD":
            head_shas.append(sha)
        elif name.startswith(HEADS):
            if name in heads:
                raise Blocked(f"cannot read the default branch of {url}: {name} listed twice")
            heads[name] = sha
    if not symrefs:
        raise Blocked(f"cannot read the default branch of {url}: its HEAD is not a symbolic ref "
                      "(detached or missing)")
    if len(symrefs) != 1:
        raise Blocked(f"cannot read the default branch of {url}: ls-remote gave {len(symrefs)} "
                      "symbolic refs, not one")
    m = re.fullmatch(r"ref: refs/heads/([^\t]*)\tHEAD", symrefs[0])
    if not m or not valid_branch(m.group(1)):
        raise Blocked(f"cannot read the default branch of {url}: bad answer {symrefs[0][:300]!r}")
    ref = HEADS + m.group(1)
    if ref not in refs:
        raise Blocked(f"default branch {ref} of {url} is not among the fetched branches")
    if len(head_shas) != 1:
        raise Blocked(f"cannot read the default branch of {url}: ls-remote gave {len(head_shas)} "
                      "commits for HEAD, not one")
    fetched = {r: sha for r, (sha, _) in refs.items()}
    if heads != fetched:
        moved = sorted(set(heads.items()) ^ set(fetched.items()))
        raise Blocked(f"the branches of {url} changed while preflight read them "
                      f"({len({r for r, _ in moved})} differ, first {moved[0][0]}); run it again")
    if head_shas[0] != fetched[ref]:
        raise Blocked(f"the HEAD of {url} is at {head_shas[0]} but {ref} is at {fetched[ref]}; "
                      "run it again")
    return ref


def branches(path):
    """Return {ref: (sha, commit time)} for every branch. Symbolic refs are BLOCKED."""
    raw = git(path, "for-each-ref", "--format=%(refname)%00%(symref)%00%(objectname)%00%(committerdate:unix)",
              HEADS, mirror=True)
    out = {}
    for line in raw.split("\n"):  # Not splitlines(): a ref name may hold U+2028 and similar.
        if not line:
            continue
        ref, symref, sha, when = line.split("\0")
        if symref:
            raise Blocked(f"mirror branch {ref} is a symbolic ref to {symref}")
        if not SHA.fullmatch(sha):
            raise Blocked(f"mirror branch {ref} has no object name")
        out[ref] = (sha, int(when))
    return out


def hits(files, paths):
    """Every file name that overlaps a path. No name is ever skipped."""
    out = []
    for f in files:
        n = claim.file_key(f)
        if not n or any(claim.overlaps(n, p) for p in paths):
            out.append(n or repr(f))
    return out


def check_claims(repo, paths, holder):
    folder = claim.claims_dir()
    with claim.Lock(folder):
        found = claim.conflicts(claim.load_all(folder), repo, paths, holder, claim.now())
    return [f"claim {claim.describe(c)}" for c, _ in found]


def pr_files(cwd, repo, number, expected):
    """Every file a PR changes, old and new names of renames. gh pr list stops at 100 files."""
    raw = run(["gh", "api", "--paginate", f"repos/{repo}/pulls/{int(number)}/files",
               "--jq", '.[] | {f: .filename, p: (.previous_filename // "")}'],
              cwd, f"gh api pull {number} files")
    names, count = [], 0
    for line in raw.splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        count += 1
        names.append(entry["f"])
        if entry["p"]:
            names.append(entry["p"])
    if count != expected:
        raise Blocked(f"pull request #{number} changes {expected} files but {count} were listed")
    return names


def check_prs(cwd, repo, paths, branch):
    raw = run(["gh", "pr", "list", "--repo", repo, "--state", "open", "--limit", str(PR_LIMIT),
               "--json", "number,author,headRefName,isDraft,isCrossRepository,changedFiles"],
              cwd, "gh pr list")
    try:
        prs = json.loads(raw)
        if not isinstance(prs, list):
            raise TypeError("not a list")
    except (ValueError, TypeError) as exc:
        raise Blocked(f"gh pr list gave output that is not a JSON list: {exc}")
    if len(prs) >= PR_LIMIT:
        raise Blocked(f"{len(prs)} open pull requests, the limit this check reads; some were not seen")
    try:
        todo = [pr for pr in prs
                if not (branch and pr["headRefName"] == branch and pr["isCrossRepository"] is False)]
        with concurrent.futures.ThreadPoolExecutor(PR_WORKERS) as pool:
            jobs = [pool.submit(pr_files, cwd, repo, pr["number"], pr["changedFiles"]) for pr in todo]
            # result() raises the first error in PR order, so any failure is BLOCKED.
            all_files = [job.result() for job in jobs]
    except (KeyError, TypeError, ValueError) as exc:
        raise Blocked(f"gh gave a pull request entry with an unexpected shape: {exc}")
    found = []
    for pr, files in zip(todo, all_files):
        try:
            matched = hits(files, paths)
            if matched:
                who = (pr.get("author") or {}).get("login", "?")
                draft = " draft" if pr.get("isDraft") else ""
                found.append(f"pr #{pr['number']}{draft} by {who} on {pr['headRefName']}: "
                             + ", ".join(matched[:5]))
        except (KeyError, TypeError, ValueError) as exc:
            raise Blocked(f"gh gave a pull request entry with an unexpected shape: {exc}")
    return found


def check_branches(path, refs, main, main_sha, paths, branch, days):
    cutoff = time.time() - days * 86400
    found = []
    for ref, (sha, when) in sorted(refs.items()):
        if ref == main or (branch and ref == HEADS + branch):
            continue
        if when < cutoff:
            continue
        # Object names, not ref names: nothing in the repository can stand in for them.
        # --no-renames: a rename lists both names, so a file moved away is still seen.
        # Plumbing diff-tree against the merge base: it reads no diff.* settings.
        base = git(path, "merge-base", main_sha, sha, mirror=True).strip()
        files = git(path, "diff-tree", "-r", "--no-renames", "--name-only", "-z", base, sha,
                    mirror=True).split("\0")
        matched = hits([f for f in files if f], paths)
        if matched:
            found.append(f"branch origin/{ref[len(HEADS):]}: " + ", ".join(matched[:5]))
    return found


def recent_main(path, main_sha, paths, days):
    log = git(path, "log", f"--since={days}.days", "--format=%h %an %s", main_sha,
              "--", *(["."] if "." in paths else paths), mirror=True)
    return [line for line in log.splitlines() if line]


def preflight(a, out):
    paths = sorted({claim.norm_path(p) for p in a.path})
    if not (0 < a.days <= 365):
        raise Blocked("--days must be more than 0 and at most 365")
    if bool(a.repo) == bool(a.repo_dir):
        raise Blocked("give exactly one of --repo and --repo-dir")
    repo = claim.norm_repo(a.repo) if a.repo else repo_from_dir(pathlib.Path(a.repo_dir).resolve())
    owner = repo.split("/")[0]
    mirrors = pathlib.Path(claim.claims_dir()).parent / "mirrors"
    mirrors.mkdir(exist_ok=True)
    print(f"preflight: {repo} paths {' '.join(paths)}", file=out)
    with claim.Lock(mirrors, f".{owner}.lock", wait=MIRROR_LOCK_WAIT, label="mirror lock"):
        path = mirror(repo)
        refs = branches(path)
        main = default_branch(path, repo, refs)
        main_sha = refs[main][0]
        conflicts = []
        conflicts += check_claims(repo, paths, a.holder)
        conflicts += check_prs(path, repo, paths, a.branch)
        conflicts += check_branches(path, refs, main, main_sha, paths, a.branch, a.days)
        info = recent_main(path, main_sha, paths, a.days)
    for line in info:
        print(f"preflight: info: on {main[len(HEADS):]} in the last {a.days:g} days: {line}", file=out)
    for c in conflicts:
        print(f"preflight: CONFLICT {c}", file=out)
    if conflicts:
        print(f"preflight: {len(conflicts)} conflicts. Do not take the claim.", file=out)
        return 1
    print("preflight: clear (claims, open pull requests, recent branches)", file=out)
    return 0


def main(argv=None, out=None):
    out = out or sys.stdout
    p = argparse.ArgumentParser(description="Look for overlapping work before taking a claim.")
    p.add_argument("--repo", help="owner/name on GitHub")
    p.add_argument("--repo-dir", help="a checkout whose origin names the repository")
    p.add_argument("--path", action="append", required=True)
    p.add_argument("--holder", help="your holder id; your own claims are not conflicts")
    p.add_argument("--branch", help="your own branch; it is not a conflict")
    p.add_argument("--days", type=float, default=14)
    a = p.parse_args(argv)
    try:
        return preflight(a, out)
    except (Blocked, claim.Blocked) as exc:
        print(f"preflight: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except claim.Refused as exc:
        print(f"preflight: BLOCKED: bad input: {exc}", file=sys.stderr)
        return 2
    except (Exception, KeyboardInterrupt) as exc:  # Unexpected: BLOCKED, never a traceback.
        print(f"preflight: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


def _quiet_stdout():
    """Send any further output to /dev/null, so the interpreter's exit flush cannot fail."""
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        if sys.stdout is not None:
            os.dup2(null, sys.stdout.fileno())
        else:
            sys.stdout = os.fdopen(null, "w")
    except (OSError, ValueError, AttributeError):
        pass


def run_main():
    """Run main and return its code. A closed or broken stdout never changes a code main
    returned and never prints a traceback: printing that fails before main returns is exit 2."""
    if sys.stdout is None:  # Started with stdout closed (>&-).
        _quiet_stdout()
    try:
        code = main()
    except SystemExit as exc:  # argparse: --help, bad arguments.
        code = exc.code if isinstance(exc.code, int) else 2
    except BrokenPipeError:
        _quiet_stdout()
        return 2
    except (Exception, KeyboardInterrupt) as exc:
        try:
            print(f"BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        except Exception:
            pass
        code = 2
    try:
        sys.stdout.flush()
    except Exception:
        _quiet_stdout()
    return code


if __name__ == "__main__":
    sys.exit(run_main())
