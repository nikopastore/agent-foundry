#!/usr/bin/env python3
"""Check an acceptance file (see schemas/acceptance.md): python3 scripts/acceptance.py <file>

Exit codes:
  0  The file is valid and every item is done or deferred with a reason.
  1  The file is valid and at least one item is open. The open items are printed.
  2  The file is missing or not valid. Report this as BLOCKED, never as a pass.
"""
import json
import os
import sys

STATES = ("open", "done", "deferred")


class Invalid(Exception):
    pass


def no_duplicates(pairs):
    keys = [k for k, _ in pairs]
    for key in keys:
        if keys.count(key) > 1:
            raise Invalid(f"the key {key!r} appears twice in one object")
    return dict(pairs)


def load(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle, object_pairs_hook=no_duplicates)
    except (OSError, ValueError) as exc:
        raise Invalid(f"cannot read {path}: {exc}")
    if not isinstance(data, dict) or not isinstance(data.get("ticket"), str) or not data["ticket"].strip():
        raise Invalid("the top level must be an object with a text 'ticket'")
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise Invalid("'items' must be a list with at least one item")
    seen = set()
    for n, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise Invalid(f"item {n} is not an object")
        for key in ("id", "criterion", "test", "state", "evidence"):
            if not isinstance(item.get(key), str):
                raise Invalid(f"item {n} needs a text '{key}'")
        for key in ("id", "criterion", "test"):
            if not item[key].strip():
                raise Invalid(f"item {n} has an empty '{key}'")
        if item["id"] != item["id"].strip():
            raise Invalid(f"item id {item['id']!r} starts or ends with a space")
        if item["id"] in seen:
            raise Invalid(f"item id {item['id']!r} appears twice")
        seen.add(item["id"])
        if item["state"] not in STATES:
            raise Invalid(f"item {item['id']!r} has state {item['state']!r}. Use one of: {', '.join(STATES)}")
        if item["state"] != "open" and not item["evidence"].strip():
            raise Invalid(
                f"item {item['id']!r} is {item['state']} with no evidence. "
                "Put the command and its result, or the reason it is deferred, in 'evidence'"
            )
    return data


def main(argv):
    if len(argv) != 2:
        print("acceptance: BLOCKED: usage: acceptance.py <file>", file=sys.stderr)
        return 2
    try:
        data = load(argv[1])
    except Invalid as exc:
        print(f"acceptance: BLOCKED: {exc}", file=sys.stderr)
        return 2
    items = data["items"]
    still_open = [i for i in items if i["state"] == "open"]
    deferred = [i for i in items if i["state"] == "deferred"]
    for item in still_open:
        print(f"OPEN {item['id']}: {item['criterion']} · test: {item['test']}")
    for item in deferred:
        print(f"DEFERRED {item['id']}: {item['evidence']}")
    done = len(items) - len(still_open) - len(deferred)
    print(f"acceptance: {data['ticket']}: {done} done, {len(deferred)} deferred, {len(still_open)} open")
    return 1 if still_open else 0


if __name__ == "__main__":
    try:
        code = main(sys.argv)
        sys.stdout.flush()
    except Exception as exc:  # Any unexpected failure is BLOCKED, never a traceback.
        try:
            print(f"acceptance: BLOCKED: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
            sys.stderr.flush()
        except Exception:
            pass
        # Exit now. A normal exit would flush the broken stdout again and give exit 120.
        os._exit(2)
    sys.exit(code)
