# Run log (TSV, one file per ticket)

Location: `$FOUNDRY_OVERLAY/state/runs/<ticket>.tsv`. Only `scripts/run_log.py` writes it.
Provides an auditable `show-me-your-work` trail for unattended and long-running tickets.

Columns (tab-separated, one header line):
`timestamp\tticket\tstep\tdecision\tcommand\tresult`

- `timestamp`: UTC ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`)
- `ticket`: ticket id
- `step`: short step label (e.g., `build`, `verify`, `e2e`, `review`, `land`)
- `decision`: what was chosen and why (one line, no tabs/newlines, no secrets)
- `command`: exact command run, or `-`
- `result`: `PASS`, `FAIL`, `BLOCKED`, `INFO`, or `SKIP`

Commands:
- `python3 scripts/run_log.py add --ticket T-1 --step verify --decision "..." --command "..." --result PASS`
- `python3 scripts/run_log.py summary --ticket T-1 [--last 10]`
