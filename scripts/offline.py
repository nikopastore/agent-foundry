"""Scoped offline overlay and advisory reconciliation. See schemas/offline.md."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claim
import review_log
import secrets_guard


EVENTS = ("start", "verified", "blocked", "merged", "decision", "continuity")
REMOTE = "~/.local/bin/foundry offline receive"
LIMIT = 65536


def require(value, message):
    if not value:
        raise claim.Refused(message)


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def store(path, value):
    text = encode(value)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temp, path)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except FileExistsError:
            if path.is_symlink() or path.read_text() != text:
                raise claim.Blocked("existing record differs")
    finally:
        os.unlink(temp)


def history(root):
    path = root / "reviews/reviews.jsonl"
    if not path.is_file() or path.is_symlink():
        raise claim.Blocked("missing review ledger")
    rows, bad = review_log.read_minimal(path)
    if bad:
        raise claim.Blocked("unreadable review history")
    return rows


def related(rows, repo, branch, sha):
    return [digest({k: v for k, v in r.items() if not k.startswith("_")})
            for r in rows if r["_repo"] == repo and
            (r.get("branch") == branch or sha.startswith(r["_sha"]))]


def policy(root):
    path = root / "protected-paths.json"
    if path.is_symlink() or not path.is_file():
        raise claim.Blocked("missing protected paths")
    data = json.loads(path.read_text())
    for key in ("protected", "tier3"):
        if not isinstance(data[key], list) or not all(isinstance(v, str) for v in data[key]):
            raise claim.Blocked("invalid protected paths")
    return digest(data)


def initialize(root, a):
    source = a.source.resolve(strict=True)
    require(not root.exists() and not root.is_symlink() and not root.resolve().is_relative_to(source),
            "choose a fresh workspace outside the snapshot")
    require(claim.TICKET.fullmatch(a.decision) and 0 < a.hours <= 72, "invalid authorization")
    for scope in a.scope:
        repo, _, ticket = scope.partition("#")
        require(claim.norm_repo(repo) == repo and claim.TICKET.fullmatch(ticket), "invalid scope")
    expires = claim.stamp(claim.now() + claim.hours_value(a.hours))
    require(not (source/"outage.json").exists(), "nested outage")
    history(source)
    require(not (source/"reviews").is_symlink(), "invalid snapshot")
    tmp = Path(tempfile.mkdtemp(dir=root.parent))
    try:
        for sub in ["state/claims", "state/decisions", "reviews", "pending", "receipts"]:
            (tmp/sub).mkdir(parents=True)
        for name in ["protected-paths.json", "routing.json", "routing-table.md", "trackers.md", "product-register.md"]:
            if (source/name).is_file() and not (source/name).is_symlink():
                shutil.copyfile(source/name, tmp/name)
        for row in claim.load_all(source/"state/claims"):
            if row["_expires"] > claim.now():
                require(row["repo"]+"#"+row["ticket"] not in a.scope, "ticket already held")
                claim.write_claim(tmp/"state/claims"/row["_file"].name, row)
        shutil.copyfile(source/"reviews/reviews.jsonl", tmp/"reviews/reviews.jsonl")
        history(tmp)
        (tmp/"reviews/reviews.jsonl").rename(tmp/"baseline.jsonl")
        (tmp/"reviews/reviews.jsonl").touch()
        info = dict(decision=a.decision, scope=sorted(set(a.scope)), expires=expires,
                    policy=policy(tmp), baseline=hashlib.sha256((tmp/"baseline.jsonl").read_bytes()).hexdigest())
        store(tmp/"outage.json", info)
        require(not root.exists() and not root.is_symlink(), "destination changed")
        os.rename(tmp, root)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return info


def validate(row):
    require(set(row) == {"decision","repo","ticket","branch","paths","event","ref","sha",
                         "base","policy","reviews","taken","sequence"}, "unknown fields")
    for key in ("decision", "ticket", "ref"):
        require(claim.TICKET.fullmatch(row[key]), "invalid reference")
    require(row["repo"] == claim.norm_repo(row["repo"]) and review_log.WORD.fullmatch(row["branch"]),
            "invalid branch or repository")
    require(row["event"] in EVENTS and re.fullmatch("[0-9a-f]{40}", row["sha"]), "invalid event")
    require(type(row["sequence"]) is int and row["sequence"] > 0, "invalid sequence")
    claim.parse_stamp(row["taken"])
    require(isinstance(row["paths"], list) and row["paths"] and
            all(claim.norm_path(p) == p and not secrets_guard.is_sensitive_filename(p)
                for p in row["paths"]), "invalid paths")
    require(isinstance(row["reviews"], list) and all(v in review_log.OUTCOMES for v in row["reviews"]),
            "invalid review")
    for field in ("policy", "base"):
        require(re.fullmatch("[a-f0-9]{64}", row[field]), "invalid digest")
    text = encode(row)
    require(len(text) <= LIMIT and not list(secrets_guard.scan_text(text)), "unsafe record")


def queue(root, info, a):
    repo = claim.norm_repo(a.repo)
    folder = root/"state/claims"
    with claim.Lock(folder), claim.Lock(root/"reviews", ".reviews.lock"):
        moment = claim.now()
        claim.lease_end(folder, repo, a.ticket, moment, 1)
        owned = next((x for x in claim.load_all(folder) if x["repo"] == repo
                      and x["ticket"] == a.ticket and x["holder"] == a.holder), None)
        require(owned and owned["_expires"] > moment, "active matching claim required")
        path = root/"baseline.jsonl"
        if hashlib.sha256(path.read_bytes()).hexdigest() != info["baseline"] or policy(root) != info["policy"]:
            raise claim.Blocked("baseline drift")
        base, bad = review_log.read_minimal(path)
        rows = history(root)
        if bad:
            raise claim.Blocked("bad baseline")
        branch = owned["branch"]
        reviews = [x["outcome"] for x in rows if x["_repo"] == repo and
                   x.get("branch") == branch and a.sha.startswith(x["_sha"])]
        row = dict(decision=info["decision"], repo=repo, ticket=a.ticket, branch=branch,
                   paths=owned["paths"], event=a.event, ref=a.ref or a.ticket, sha=a.sha,
                   base=digest(related(base, repo, branch, a.sha)), policy=info["policy"],
                   reviews=reviews, taken=owned["taken_at"])
        sequence = 0
        for queued in (root/"pending").glob("*.json"):
            existing = json.loads(queued.read_text())
            validate(existing)
            require(digest(existing) == queued.stem, "corrupt queue")
            number = existing.pop("sequence")
            if existing == row:
                return {"queued":queued.stem}
            sequence = max(sequence, number)
        row["sequence"] = sequence + 1
        validate(row)
        key = digest(row)
        store(root/"pending"/(key+".json"), row)
        return {"queued":key}


def receive(root, row):
    validate(row)
    if (root/"outage.json").exists() or (root/"outage.json").is_symlink():
        raise claim.Blocked("destination must be authoritative")
    inbox = root/"state/offline-inbox"
    if inbox.is_symlink() or (root/"state").is_symlink():
        raise claim.Blocked("invalid inbox")
    folder = root/"state/claims"
    with claim.Lock(folder), claim.Lock(root/"reviews", ".reviews.lock"):
        rows = history(root)
        conflicts = []
        if policy(root) != row["policy"]:
            conflicts.append("policy")
        for live in claim.load_all(folder):
            if live["repo"] == row["repo"] and live["_expires"] > claim.now() and (
                    live["ticket"] == row["ticket"] or live.get("branch") == row["branch"]
                    or claim.any_overlap(live["paths"], row["paths"])):
                conflicts.append("claim")
                break
        if digest(related(rows, row["repo"], row["branch"], row["sha"])) != row["base"]:
            conflicts.append("review")
        key = digest(row)
        if not conflicts:
            inbox.mkdir(mode=0o700, exist_ok=True)
            store(inbox/(key+".json"), {"advisory":True, "record":row})
        return dict(id=key, conflicts=conflicts, staged=not conflicts)


def delivery(a, row):
    if a.target:
        return receive(a.target, row)
    done = subprocess.run(["ssh", "-oBatchMode=yes", "-oConnectTimeout=5", a.host, REMOTE],
                          input=encode(row), capture_output=True, text=True, timeout=30, check=True)
    reply = json.loads(done.stdout)
    if not isinstance(reply, dict):
        raise claim.Blocked("invalid acknowledgement")
    return reply


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init")
    init.add_argument("--source", type=Path, required=True)
    init.add_argument("--decision", required=True)
    init.add_argument("--scope", action="append", required=True)
    init.add_argument("--hours", type=int, required=True)
    q = sub.add_parser("queue")
    for name in ("repo", "ticket", "holder", "sha"):
        q.add_argument("--"+name, required=True)
    q.add_argument("--event", choices=EVENTS, required=True)
    q.add_argument("--ref")
    sub.add_parser("status")
    sub.add_parser("receive")
    targets = sub.add_parser("sync").add_mutually_exclusive_group(required=True)
    targets.add_argument("--target", type=Path)
    targets.add_argument("--host")
    a = p.parse_args(argv)
    code = 0
    try:
        root = Path(os.environ["FOUNDRY_OVERLAY"])
        require(root.is_absolute(), "absolute overlay required")
        if a.action == "init":
            result = initialize(root, a)
        elif a.action == "receive":
            raw = sys.stdin.read(LIMIT+1)
            require(len(raw) <= LIMIT, "oversized input")
            result = receive(root, json.loads(raw))
        else:
            info = json.loads((root/"outage.json").read_text())
            if a.action == "queue":
                result = queue(root, info, a)
            else:
                if a.action == "sync" and a.host:
                    require(re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9._-]*", a.host), "invalid SSH alias")
                result = dict(expires=info["expires"], expired=claim.now() >= claim.parse_stamp(info["expires"]),
                              pending=0, staged=0, conflicts={})
                for subdir in ("pending", "receipts"):
                    if not (root/subdir).is_dir() or (root/subdir).is_symlink():
                        raise claim.Blocked("missing or invalid queue folder")
                for path in sorted((root/"pending").glob("*.json")):
                    if path.is_symlink():
                        raise claim.Blocked("invalid queued file")
                    row = json.loads(path.read_text())
                    validate(row)
                    key = digest(row)
                    require(path.stem == key and row["decision"] == info["decision"]
                            and row["repo"]+"#"+row["ticket"] in info["scope"], "invalid queue")
                    ack = root/"receipts"/path.name
                    if ack.is_symlink():
                        raise claim.Blocked("invalid acknowledgement")
                    if ack.exists():
                        require(json.loads(ack.read_text()) == {"staged":key}, "invalid acknowledgement")
                    if a.action == "sync":
                        reply = delivery(a, row)
                        if reply["id"] != key or not isinstance(reply["conflicts"], list):
                            raise claim.Blocked("invalid response")
                        if reply["staged"] is True and not reply["conflicts"]:
                            store(ack, {"staged":key})
                        elif reply["staged"] is False and reply["conflicts"]:
                            require(all(v in ("policy","claim","review") for v in reply["conflicts"]), "invalid conflict")
                            result["conflicts"][key] = reply["conflicts"]
                            code = 1
                        else:
                            raise claim.Blocked("inconsistent response")
                    result["staged" if ack.exists() and key not in result["conflicts"] else "pending"] += 1
    except claim.Refused as exc:
        code, result = 1, {"refused":str(exc) if str(exc) in ("ticket outside outage scope", "outage authorization expired") else "invalid request"}
    except (OSError, KeyError, ValueError, TypeError, AttributeError, RecursionError, claim.Blocked,
            subprocess.SubprocessError):
        code, result = 2, {"blocked":"check snapshot, state and transport"}
    print(json.dumps(result, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
