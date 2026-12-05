# Golden Tasks

Store one JSON manifest per real merged task (`T1`–`T3`) in `$FOUNDRY_OVERLAY/golden/<id>.json`.
Used by `scripts/eval_golden.py` and `/harness-audit` to place new models and prune obsolete rules.

```json
{
  "id": "rf-101",
  "repo": "owner/name",
  "base_sha": "<40-char commit id>",
  "ticket": "RF-101",
  "tier": "T2",
  "acceptance_file": "artifacts/RF-101/acceptance.json",
  "verify_cmd": "python3 scripts/verify.py",
  "held_out_cmd": "python3 -m unittest tests/held-out/test_rf101.py"
}
```
