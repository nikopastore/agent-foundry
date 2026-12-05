# Acceptance file (JSON, one file per ticket)

```
{"ticket":"<id>",
 "items":[{"id":"A1","criterion":"<from the packet>","test":"<test id>",
           "state":"open|done|deferred","evidence":"<command and result, or the reason>"}]}
```

The coordinator writes the file with every item `open`. The worker changes only `state` and
`evidence`. `done` needs the command and its result. `deferred` needs the reason and who
agreed. `python3 scripts/acceptance.py <file>` checks the file: exit 0 when no item is open,
exit 1 with the open items, exit 2 (BLOCKED) when the file is missing or not valid. A report
that says the ticket is complete must show this command with exit 0.

The script checks the shape of the file and that `evidence` is not empty. It cannot tell if
the evidence is true, and it cannot tell who changed a line. It prints each deferred item
with its reason. The reviewer reads the evidence and every deferred item.
