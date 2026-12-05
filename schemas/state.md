# State file (one file per ticket, for a session that resumes the work)

```
ticket: <id>
head: <sha of the last commit this state describes>
done: <acceptance ids that are done>
next: <the one step to do next>
blocked: <what stops the work, or "nothing">
notes: <facts the next session cannot get from the diff>
```

The worker writes this file again after each acceptance item and before it stops. A new
session reads the packet, this file and `git log`, then does `next`. The file holds no
secrets and no reasons for the design. If `head` is not the branch head, do not trust the
file: read the diff first.
