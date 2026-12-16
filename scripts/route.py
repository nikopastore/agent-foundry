"""Plan one Foundry handoff. See schemas/routing.md."""
import argparse
import json
import os
from pathlib import Path
import re

KINDS = ("routine", "precision", "architecture", "debug", "coordination",
         "mechanical", "experiment", "domain")
EFFORT = ("low", "high", "xhigh")
LOCAL = {"mechanical", "experiment", "domain"}


class InvalidArguments(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError


def hint(tier, one_way=False, repair=False):
    if tier not in ("T0", "T1", "T2") or one_way:
        return {"status": "manual", "reason": "confirm tier, ownership and approvals"}
    if repair:
        return {"status": "reassess", "reason": "confirm failure and budgets before routing"}
    return {"status": "provisional", "kind": "precision" if tier == "T2" else "routine",
            "effort": "low", "reason": "confirm complexity, tier and scope at intake"}


def pins():
    folder = os.environ.get("FOUNDRY_OVERLAY")
    if not folder or not Path(folder).is_absolute():
        raise ValueError
    config = json.loads((Path(folder) / "routing.json").read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError
    return config


def target(config, key, effort):
    model = config[key]
    if not isinstance(model, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,119}", model):
        raise ValueError
    if key in LOCAL:
        lower = model.lower()
        family = "local"
        if lower.startswith(("gemma", "gemini")):
            family = "google"
        elif lower.startswith("claude"):
            family = "anthropic"
        return dict(runner="local", model=model, family=family, advisory=True, argv=[])
    if key in ("sol", "astra"):
        if not model.startswith("gpt-"):
            raise ValueError
        if key == "sol":
            argv = ["hermes", "--model", model, "--reasoning", effort]
        else:
            argv = ["codex", "exec", "--model", model, "-c", f'model_reasoning_effort="{effort}"']
        family = "openai"
    elif key == "opus" and model.startswith("claude-"):
        argv = ["claude", "--model", model, "--effort", effort]
        family = "anthropic"
    elif key == "gemini" and model.startswith("gemini-"):
        argv = ["agy", "--model", model]
        family = "google"
    else:
        raise ValueError
    return dict(runner=argv[0], model=model, family=family, argv=argv)


def advance(a):
    if a.previous is None and a.result is None:
        return
    if not a.previous or not a.result or a.local_failures or a.ci_failures:
        raise ValueError
    old = json.loads(a.previous.read_text(encoding="utf-8"))
    if (not isinstance(old, dict) or old["status"] != "plan"
            or old["tier"] not in ("T0", "T1", "T2") or old["tier"] > a.tier
            or old["kind"] != a.kind or old["effort"] not in (*EFFORT, None)):
        raise ValueError
    for key in ("local_failures", "ci_failures"):
        if type(old[key]) is not int or old[key] < 0:
            raise ValueError
    a.blocked = a.blocked or a.result == "blocked"
    a.local_failures = old["local_failures"] + int(a.result == "local-fail")
    a.ci_failures = old["ci_failures"] + int(a.result == "ci-fail")
    previous = EFFORT.index(old["effort"] or "low")
    a.prior_effort = EFFORT[max(EFFORT.index(a.prior_effort), min(2, previous + 1))]


def decide(a):
    advance(a)
    if a.blocked or not 0 <= a.local_failures < 3 or not 0 <= a.ci_failures < 2:
        return 2, dict(status="stop", reason="blocked verification or invalid/exhausted budget")
    tier, kind = a.tier, a.kind
    if (tier == "T3" or a.one_way or (kind in LOCAL and tier == "T2")
            or (kind == "mechanical" and tier != "T0")):
        return 1, dict(status="manual", reason="owner or coordinator decision required")
    failures = a.local_failures + a.ci_failures
    floor = int(kind in ("architecture", "debug", "coordination"))
    level = min(2, max(floor + failures, EFFORT.index(a.prior_effort)))
    effort = EFFORT[level]
    key = "astra"
    if kind in LOCAL and not failures and not level:
        key, effort = kind, None
    elif kind == "coordination":
        key = "sol"
    elif kind == "routine" and tier in ("T0", "T1") and not level:
        key = "sol"
    if kind in LOCAL and key not in LOCAL:
        return 1, dict(status="manual", reason="local-only work requires a new decision before rerouting")
    config = pins()
    worker = target(config, key, effort)
    reviewer = target(config, a.reviewer, "high")
    if worker["family"] == reviewer["family"]:
        raise ValueError
    return 0, dict(status="plan", tier=tier, kind=kind, effort=effort, worker=worker,
                   reviewer=reviewer, local_failures=a.local_failures, ci_failures=a.ci_failures,
                   reason=f"{tier} {kind}, {failures} verified failures, prior floor {a.prior_effort}")


def main(argv=None):
    p = InvalidArguments(description=__doc__)
    p.add_argument("tier", choices=("T0", "T1", "T2", "T3"))
    p.add_argument("kind", choices=KINDS)
    p.add_argument("--one-way", action="store_true")
    p.add_argument("--blocked", action="store_true")
    p.add_argument("--local-failures", type=int, default=0)
    p.add_argument("--ci-failures", type=int, default=0)
    p.add_argument("--prior-effort", choices=EFFORT, default="low")
    p.add_argument("--reviewer", choices=("opus", "gemini"), default="opus")
    p.add_argument("--previous", type=Path)
    p.add_argument("--result", choices=("local-fail", "ci-fail", "blocked"))
    try:
        a = p.parse_args(argv)
        code, plan = decide(a)
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        code, plan = 2, dict(status="stop", reason="invalid arguments, routing pins or retry state")
    print(json.dumps(plan, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
