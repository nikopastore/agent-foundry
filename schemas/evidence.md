# Behavioral evidence

The independent verifier owns plans and checks. Run only trusted commands and code on an
isolated test host without credentials. Temporary directories and scrubbed environments do
not provide a sandbox. Keep plans, receipts and test data outside the candidate checkout.
Use synthetic labels and aggregate observations only.

Both runners require Python 3.11 or later. The trusted checker runs with -I -P in a fresh
directory. Its first argument (sys.argv[1]) is the absolute path to the snapshot or checkout.
Read data there. Never import candidate code in the checker. If execution is needed, launch
a separate child with captured output and independently check its behavior. Never forward
child output as a verdict. A shared OS identity cannot isolate hostile code. Use a separate
sandbox and independent observations for that case. These reports are for trusted trials.

## Golden tasks

Keep the existing golden manifest. Add two private overlay files beside it, named after its
id. For demo.pin use the following JSON, replacing the placeholders with real values.

```json
{"reference":"<full reference commit>","files":["src/lib.py"],"fixtures":["test.py"],
 "failure":"seven-items","sha256":"<SHA-256 of demo.py>"}
```

demo.py is a trusted independent Python checker. It runs from stdin in isolated Python mode
with the golden scrubbed environment. It sees the selected regular files or directories
from a commit plus the fixtures from the reference revision. The two path selections
must be disjoint. Use explicit file lists when selecting files from the same folder.
Keep runner configuration outside candidate paths and disable automatic test discovery. Pin dependencies
in the verifier environment. Use immutable fixtures and a separate test runner. The checker
must exit 2 on unavailable prerequisites. Exit 1 for a checker crash or incomplete coverage. On a completed test run,
exit zero and print only JSON such as {"tests":2,"failed":["seven-items"]}. List only genuine
assertion failures by stable ID. On success use an empty failure list.

```sh
python3 scripts/calibrate.py run --task demo --repo-dir /path/to/project
python3 scripts/calibrate.py run --task demo --repo-dir /path/to/project \
  --candidate "$HEAD_SHA" --model model-v1 --variant rule-on --trial run1 --seconds 50 --cost 0
python3 scripts/calibrate.py report
```

Every run requires the named failure on the base and a passing reference with the same
test count. Each candidate must descend from the base. Use a fresh trial ID for each
independent attempt and reuse it for retries. Record model version in the model ID.
Report elapsed builder seconds and cost in a consistent currency or omit unknown values.
The first recorded candidate per task configuration, kit revision, model, variant and trial
determines pass_at_1. A calibration alone earns no score. Exit 1 means candidate failure.
Exit 2 means blocked. State lives in state/calibration.jsonl. Reports exclude obsolete
manifest, fixture revision, Python version and checker combinations. When dependencies apply, include the dependency
lock digest in the pin and check it in the verifier before running tests. The report lists
historical calibration for that specification. It does not probe installed dependencies. This measures the selected behavioral
checks only. Keep full repo verification and acceptance review separate.

## Journey receipts

The independent verifier defines the criteria before the build and pins the reviewed
commit in a separate copy for each run. Keep that plan under the verifier's control.
Only accept the plan and receipt directly from that verifier. An editable copy of both
cannot establish provenance. Example plan.json for a local runner follows.

```json
{"ticket":"T1","environment":"local","commit":"<full commit SHA>","verifier":"/opt/verification/verify_flow.py",
 "sha256":"<SHA-256 of the verifier bytes>",
 "criteria":[{"id":"A1","scenario":"seven-items","expected":"7"}]}
```

The external Python verifier must exercise the local checkout and emit only a JSON list in plan order.
For example, [{"id":"A1","scenario":"seven-items","observed":"7","assertions":1,"passed":true}].
Use exit 0 for success, 1 for a completed failure and 2 for unavailable checks.
Keep separate sanitized traces in the verifier run folder.

```sh
python3 scripts/journey.py run --repo-dir /path/to/project --plan plan.json --receipt run1.json
python3 scripts/journey.py check --sha "$HEAD_SHA" --plan plan.json --receipt run1.json
```

Supply the repository root. Put the plan, verifier and fresh receipt outside the repo.
Use a clean disposable clone. Ignored files such as build output block the run before
and after verification. Write build output and caches to a separate temporary directory.
Use python3 -B when running the kit against itself to avoid creating bytecode caches.
The verifier receives a minimal test environment. Keep PATH limited to trusted programs.
Use a fresh receipt path per run. The wrapper checks clean HEAD before and after the run.
The receipt includes the plan hash, result digest, observed counts and values, environment,
ticket, time and revision. A digest detects accidental changes. It cannot authenticate the
producer or prove which server a runner contacted. Inspect verifier provenance independently.
Pass --ticket T1 --journey-plan plan.json --journey-receipt run1.json to land_pr.py for reporting only.
These reports never grant or remove approval.

## Refresh

Run python3 scripts/install_skills.py twice from the stable checkout. The second run should
report unchanged links. For each Hermes profile set HERMES_HOME to that profile directory
and use --target hermes. OpenCode uses ~/.config/opencode/skills. Verify discovery in fresh
sessions. Existing conversations may hold an older copy.

Use UTF-8 paths and 40-character Git SHA-1 commit IDs. Run scores from a Git checkout.
A modified kit is marked dirty. Keep trial kits clean for comparable results. Keep verifier
output outside the checkout, including Python caches and coverage data.
Once both controls pass and the candidate revision is validated, checker errors or missing
coverage on that candidate count as failed attempts. Git and host I/O failures, timeouts
and explicit verifier exit 2 are BLOCKED and do not produce a trial score. Excluding timeouts can inflate pass_at_1. Inspect the reason before retrying.
For paired trials hold model version, task, budget and grader constant. Compare repeated
trials by variant. Keep rules on inconclusive results.
