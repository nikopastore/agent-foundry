#!/usr/bin/env python3
"""secrets-guard: zero-dependency secret scanner and redactor.

  secrets_guard.py scan PATH
  secrets_guard.py scan --staged --repo DIR
  secrets_guard.py scan --diff --repo DIR --base REF --head <40 hex>

Never prints matched secret values (only file:line rule).
Exit 0 clean. Exit 1 secret findings or bad arguments. Exit 2 BLOCKED.
"""
import argparse
import os
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import foundry_gate as fg  # noqa: E402
from claim import Blocked, Refused  # noqa: E402

PATTERNS = (
    ("anthropic-key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}")),
    ("openai-key", re.compile(r"sk-(?:proj-)?[A-Za-z0-9_\-]{32,}")),
    ("github-token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("github-pat", re.compile(r"github_pat_[A-Za-z0-9_]{50,}")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("google-api-key", re.compile(r"AIza[0-9A-Za-z_\-]{35}")),
    ("slack-token", re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}")),
    ("stripe-live-key", re.compile(r"\b[sr]k_live_[0-9a-zA-Z]{20,}")),
    ("private-key-block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP |ENCRYPTED )?PRIVATE KEY-----")),
    ("service-account-json", re.compile(r'"type"\s*:\s*"service_account"')),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
    ("generic-assignment", re.compile(
        r"""(?i)\b(?:api[_-]?key|secret|token|passwd|password)\b\s*[:=]\s*['"][A-Za-z0-9_\-/+=]{24,}['"]""")),
)
PLACEHOLDER = re.compile(r"(?i)(example|placeholder|your[_-]|replace|changeme|xxxx|dummy|fake|test[_-]?key|<.*>|\$\{)")
BAD_NAMES = re.compile(
    r"(?i)(^\.env(\..+)?$|\.pem$|\.p12$|\.pfx$|\.jks$|\.keystore$|\.mobileprovision$"
    r"|^id_(?:rsa|ed25519|ecdsa)$|^AuthKey_.*\.p8$|service[-_]account.*\.json$|\.npmrc$)"
)
ALLOWED_NAMES = {".env.example", ".env.sample", ".env.template"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next", "artifacts",
             ".pnpm-store", ".turbo", ".cache"}
SECRET_ENV_NAME = re.compile(r"(?i)(key|token|secret|password|passwd|credential)")
MAX_BYTES = 2_000_000


def known_env_secrets():
    vals = []
    for k, v in os.environ.items():
        if SECRET_ENV_NAME.search(k) and len(v) >= 8 and not v.isdigit():
            vals.append(v)
    return sorted(set(vals), key=len, reverse=True)


def redact(text):
    """Strip live environment secrets and secret-shaped patterns from text."""
    if not text:
        return text
    for v in known_env_secrets():
        text = text.replace(v, "[REDACTED]")
    for name, rx in PATTERNS:
        text = rx.sub(f"[REDACTED:{name}]", text)
    return text


def scan_text(text, env_secrets=None):
    """Yield (line_no, rule) for each secret finding without exposing matched text."""
    secrets = known_env_secrets() if env_secrets is None else env_secrets
    for ln, line in enumerate(text.splitlines(), 1):
        for name, rx in PATTERNS:
            m = rx.search(line)
            if m and not PLACEHOLDER.search(m.group(0)) and not (
                name == "generic-assignment" and PLACEHOLDER.search(line)
            ):
                yield ln, name
        for v in secrets:
            if v in line:
                yield ln, "live-env-secret"
                break


def is_sensitive_filename(name):
    base = pathlib.PurePosixPath(name).name
    return bool(BAD_NAMES.search(base) and base not in ALLOWED_NAMES)


def scan_bytes(label, data):
    findings = []
    if is_sensitive_filename(label):
        findings.append((label, 0, "sensitive-filename"))
        return findings
    if len(data) > MAX_BYTES or b"\0" in data[:4096]:
        return findings
    text = data.decode("utf-8", errors="ignore")
    for ln, rule in scan_text(text):
        findings.append((label, ln, rule))
    return findings


def scan_file(path, label=None):
    p = pathlib.Path(path)
    name = label or str(p)
    if is_sensitive_filename(p.name):
        return [(name, 0, "sensitive-filename")]
    try:
        if p.stat().st_size > MAX_BYTES:
            return []
        data = p.read_bytes()
    except OSError as exc:
        raise Blocked(f"cannot read {path}: {exc}")
    return scan_bytes(name, data)


def scan_tree(root):
    p = pathlib.Path(root)
    if p.is_symlink() and not p.exists():
        return [(p.name, 0, "sensitive-filename")] if is_sensitive_filename(p.name) else []
    if not p.exists():
        raise Blocked(f"path does not exist: {root}")
    if p.is_file():
        return scan_file(p, p.name)
    findings = []
    for dirpath, dirnames, filenames in os.walk(p):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            full = pathlib.Path(dirpath) / fn
            rel = full.relative_to(p).as_posix()
            if full.is_symlink() and not full.exists():
                if is_sensitive_filename(fn):
                    findings.append((rel, 0, "sensitive-filename"))
                continue
            findings.extend(scan_file(full, rel))
    return findings


def scan_staged(repo_dir):
    folder = fg.repo_dir_of(repo_dir)
    out = fg.git(folder, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR")
    if out is None:
        raise Blocked("cannot list staged files")
    files = [n for n in out.decode("utf-8", "surrogateescape").split("\0") if n]
    findings = []
    for rel in files:
        if is_sensitive_filename(rel):
            findings.append((rel, 0, "sensitive-filename"))
            continue
        blob = fg.git(folder, "show", f":{rel}")
        if blob is not None:
            findings.extend(scan_bytes(rel, blob))
    return findings


def scan_diff(repo_dir, base_ref, head_sha):
    folder = fg.repo_dir_of(repo_dir)
    if not fg.SHA.fullmatch(head_sha):
        raise Refused(f"--head must be 40-hex commit id: {head_sha!r}")
    base_sha = fg.resolve_base(folder, base_ref)
    if not fg.has_commit(folder, head_sha):
        raise Blocked(f"cannot read commit {head_sha[:12]}")
    files = fg.changed_files(folder, base_sha, head_sha)
    findings = []
    for rel in files:
        if is_sensitive_filename(rel):
            findings.append((rel, 0, "sensitive-filename"))
            continue
        blob = fg.git(folder, "show", f"{head_sha}:{rel}")
        if blob is not None:
            findings.extend(scan_bytes(rel, blob))
    return findings


def cmd_scan(a, out):
    if not a.diff and (a.base is not None or a.head is not None):
        raise Refused("--base and --head require --diff")
    if a.staged:
        findings = scan_staged(a.repo or ".")
    elif a.diff:
        if not (a.base and a.head):
            raise Refused("--diff requires --base and --head")
        findings = scan_diff(a.repo or ".", a.base, a.head)
    else:
        findings = []
        for target in (a.path or ["."]):
            findings.extend(scan_tree(target))
    for path, ln, rule in findings[:100]:
        print(f"secrets-guard: SECRET {path}:{ln} {rule}", file=out)
    if findings:
        print(f"secrets-guard: REFUSED {len(findings)} secret finding(s)", file=out)
        out.flush()
        return 1
    print("secrets-guard: PASS 0 secret findings", file=out)
    out.flush()
    return 0


def parser():
    p = argparse.ArgumentParser(description="Zero-dependency secret scanner and redactor.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("path", nargs="*")
    s.add_argument("--staged", action="store_true")
    s.add_argument("--diff", action="store_true")
    s.add_argument("--repo")
    s.add_argument("--base")
    s.add_argument("--head")
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 1
    try:
        return cmd_scan(a, out)
    except Refused as exc:
        print(f"secrets-guard: REFUSED: {exc}", file=sys.stderr)
        return 1
    except Blocked as exc:
        print(f"secrets-guard: BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"secrets-guard: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
