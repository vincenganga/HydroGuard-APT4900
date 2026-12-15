# Changelog

## 2026-11-30 - Evaluation Lambda crashed at start-up (found by integration tests F-03/F-04)

**Symptom.** F-03 and F-04 failed: no alert record appeared. The evaluation
Lambda crashed on every invocation with `KeyError: 'READINGS_TABLE'`.

**Cause.** `Repository.__init__` looked up all four table names when it was
built, including `READINGS_TABLE`. Terraform correctly gives the evaluation
function only the thresholds, alerts and subscribers tables (its role has no
access to the readings table, only to the readings *stream*), so the function
failed before it could evaluate anything. The unit tests did not catch it
because they replaced `Repository` with a stand-in and never built a handler
the way Lambda does.

**Fix.**
1. `Repository` resolves a table name the first time that table is used
   (`READINGS_TABLE` is needed only by ingestion). If a function uses a table
   it was not given, it raises a clear `RuntimeError` naming the variable.
   No `READINGS_TABLE` was added to the evaluation function and its IAM role
   is unchanged.
2. New `tests/unit/test_lambda_environment.py`: parses
   `infra/modules/*/main.tf` for each Lambda's environment variables, builds
   the handler via its real `_build()` with ONLY those variables plus the
   Lambda runtime's own, and runs it against in-memory AWS (moto). It also
   checks every required `os.environ["X"]` in `src/` is set by Terraform. I
   confirmed it reproduces `KeyError: 'READINGS_TABLE'` on the old code.
   Ingestion now has `_build()` like evaluation so both are built the same way.
3. A breach with no eligible subscribers is logged at ERROR
   (`no_eligible_subscribers`, counts only) and the alert record is still
   written with `attempted_count = 0` (so F-06 is testable). Every selected
   subscriber being rejected is also logged at ERROR (`no_recipient_accepted`).
4. Integration tests fail fast, with the reason, when the evaluation function
   crashes (CloudWatch Logs: traceback, timeout, import error) or its stream
   trigger reports a problem, instead of waiting out the timeout. The "no
   alert" check (F-02) also confirms the evaluator is healthy first, since a
   crashed evaluator would otherwise look like a pass.

**Infrastructure impact.** None to resources or IAM. Both Lambda functions
share one zip, so `terraform plan` shows both functions updated in place
(new `source_code_hash`).

## 2026-11-30 - Only the sender's own address received alerts (F-03/F-04, attempted 3, accepted 1)

**Symptom.** One of three subscribers accepted, the one whose address is the
sender identity. The others were rejected with an SES error code.

**Cause (working hypothesis, consistent with the evidence).** `ses:SendEmail`
was allowed only on the sender identity's ARN. In the SES sandbox a send also
seems to be authorised against each recipient identity. I did not find this
stated in the AWS documentation, so treat it as observed behaviour. The exact
error code was not included in the report (expected `AccessDenied`).

**Fix.**
1. `infra/modules/alerting`: `ses:SendEmail` resource widened to
   `arn:aws:ses:<region>:<account>:identity/*` (account from
   `data.aws_caller_identity`, region from a new module variable) with a
   `StringEquals` condition on `ses:FromAddress` = the sender. Action unchanged.
   See D-23.
2. `test_terraform_guardrails.py` now checks every IAM statement: wildcard
   actions and unscoped `"*"` resources are forbidden (and tested against bad
   examples). The only exceptions are `dynamodb:ListStreams` on `*` (D-19), this
   exact scoped SES statement, and log-group `:*`. Deny statements are ignored.
3. Alert records carry `failure_codes` (code -> count); each rejected
   recipient is logged with its error code (never the address). The integration
   test prints the codes when recipients fail unexpectedly. See D-24.

**Infrastructure impact.** In-place updates only: the evaluation role policy,
and both Lambda functions (new code hash). No creates or destroys.
## 2026-12-01 - Increment 1 verified on real AWS

111 unit tests passed locally. Against the deployed stack: F-02, F-03, F-04, F-06, F-09 and the boundary
cases pass; R-02 passes (3 attempted, 2 accepted, the others still alerted, record written). F-05 read
by eye: TEST label, location, reading, threshold, UTC time, opt-in footer and the "prototype, simulated
data" line were all present.

**F-01 (first attempt).** The one-hour window aligned to the clock (10:00 to 11:00 UTC) counted 11
readings, because the schedule was enabled 46 s after the 10:00 tick, so the 10:00 reading never existed.
The table held 12 consecutive scheduled readings from 10:05 to 11:00 UTC, 5 minutes apart, and the
rolling one-hour window starting at 10:05 passed (12 of 12). Report it as: the first attempt missed one
tick because the schedule was switched on late; the rerun passed.

**F-05 finding (D-25).** Both Gmail inboxes put the alert in Spam with "this message isn't authenticated".

**D-23 confirmed.** Before the IAM change 1 of 3 sends were accepted; after it, 3 of 3.

## 2026-12-02 - Increment 2 (code only, nothing applied)

Cognito (staff, hosted UI + PKCE), API Gateway REST + API Lambda, S3 + CloudFront hosting, static dashboard,
staff-user script, and the unit tests for all of it (261 passing locally). See DEVIATIONS D-26 to D-36.
## 2026-12-04 - Increment 2 verified on real AWS

Real-AWS checks: 16 of 16 integration tests pass; CloudFront needed no account verification; the Cognito
hosted-UI prefix domain works in af-south-1.

## 2026-12-04 - Increment 3 (code only, nothing applied)

* Dashboard: stale-data warning (D-37) and a real 24-hour chart window (D-38); gateway-response drift removed (D-39).
* `schedule_until` hard stop for scheduled readings (D-40).
* CI: `ci/` Terraform stack (OIDC provider, plan and apply roles), `ci.yml`, manual gated `deploy.yml` (D-41, D-42), Checkov with 79 documented skips (0 failed).
* Scripts: P-01/P-02, R-01, K-02, S-01 expired-token helper, CI policy simulator check.
* Docs: SECURITY_REVIEW, CI_SETUP, CI_PERMISSIONS, K_TESTS.
* 540 unit tests pass locally.

## 2026-12-14 - Final integration run and demonstration checks

* `test_dashboard_layer.py`: 18 of 18 on real AWS (F-07 now stale-aware, D-48).
* `demo_trigger.sh`: breach → SES accepted 3 of 3 → dashboard DANGER and a new alert row. `demo_backend.sh`: 5 of 5 rows MATCH (D-47).
* F-05: on 14 Dec the alert landed in Gmail Spam (D-25).

## 2026-12-15 - Measured results and dashboard redesign

* 00:02 EAT: 656 unit tests pass in the full private repository (603 in the public copy; the private-only export tooling tests are excluded).
* About 08:00 EAT: dashboard redesign applied (only the three dashboard files in S3 changed; no API change). F-05: the alert arrived in the Inbox.
* P-01 (about 08:20 EAT): 30 runs, median 2.606 s, p95 2.821 s, max 4.704 s: **Pass** (targets 5 s and 10 s). `docs/evidence/p01-20261215T052028Z.json`.
* K-01 (Billing console): month to date $0.01, forecast $0.04, SES only: **not met** (NFR-08, D-16). K-02: **Pass** (DynamoDB 40% read, 28% write; CloudWatch alarms 10%).
* Security evidence S-02 to S-06 collected (`docs/evidence/security-evidence-20261215.txt`); S-01 real expired token refused with 401.
* About 16:04 and 18:21 EAT: 656 unit tests pass again (18.73 s and 15.83 s).
* About 16:08 EAT: integration suite (`HYDROGUARD_INTEGRATION=1 pytest tests/integration -v -s`): 25 collected, 24 passed, 1 skipped,
  in 105.81 s. All 18 dashboard-layer tests (F-07 included) and 6 pipeline tests pass; F-01 is skipped because it needs the schedule on
  for a full hour (its result is the one of 1 Dec).
* Public copy: `docs/evidence/` added (P-01 timings, K-02 result, security evidence). In the public security evidence file the raw output
  of the two S-06 keyword searches (`git log -p -S AKIA`, `git grep AKIA`) is replaced by a four-line note, because it listed the private
  export tooling; the S-06 result is unchanged.
* Not run: R-01, P-02, P-03, S-07, S-08, U-01, C-01; CI roles and workflows not applied (NFR-14 not shown).

