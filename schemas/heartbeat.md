# Heartbeat line (one file per session, last line is current)

```
<UTC ISO-8601 from the system clock> <role> <ticket or "-"> <state> <last action>
```

`state` is one of: working, waiting-ci, waiting-review, waiting-owner, at-prompt, idle, done.
A watchdog script, not an agent, reads these and flags a session with no new line inside its
window or one sitting in `at-prompt`. Take the time from the clock; never estimate it.
