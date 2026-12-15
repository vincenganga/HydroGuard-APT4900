# HydroGuard: a serverless flood early warning and alert system

Final-year project for **APT 4900 (USIU-Africa)**, *"A Cloud-Based Disaster Early Warning and Alert System for
Flood-Prone Communities"*.

A simulated river gauge produces a water-level reading. If the reading is **at or above the danger threshold**
(4.00 m by default), every opted-in subscriber gets an alert email within seconds. Staff sign in to a web dashboard to see the
latest level, the last 24 hours, the alert history and, if they are responders, to change the threshold.

Everything is serverless on AWS, defined in Terraform, and runs in **Africa (Cape Town), `af-south-1`** (only the
billing alarm is in `us-east-1`). It is a **proof of concept with simulated data**: it does not replace official
warnings from the Kenya Meteorological Department.

| | |
|---|---|
| Status | Core pipeline and dashboard layer **built, deployed and tested on real AWS**. CI/CD workflows are written but not yet activated (NFR-14 not shown). |
| Results | 16 of 26 tests passed, 2 partly verified, 1 not met (K-01: $0.01, SES only), 7 not run (R-01, P-02, P-03, U-01, C-01, S-07, S-08). P-01: median 2.606 s, p95 2.821 s (targets 5 s and 10 s). K-02: all services below their free allowances (DynamoDB 40% read, 28% write; CloudWatch alarms 10%). See `docs/TRACEABILITY.md` |
| Tests | The full private repository has 656 unit tests, which all passed on 15 December 2026; the public copy has 603, because the 53 tests of the private-only export tooling are excluded. 25 integration tests against the deployed stack (7 pipeline, 18 dashboard layer); last full run 15 December 2026: 24 passed, 1 skipped (F-01, which needs the schedule on for an hour; it passed on 1 December), in 105.81 s |
| Cost | $0.01 in December 2026 (to 15 December), all Amazon SES email: SES has no free tier (about $0.16 per 1,000 emails), so the $0.00 target (NFR-08) is not met. See [Cost](#cost) |

---

## Contents
1. [Architecture](#architecture)
2. [Database: tables and keys](#database-tables-and-keys)
3. [The statistics API](#the-statistics-api)
4. [How the backend reads DynamoDB](#how-the-backend-reads-dynamodb)
5. [Run and deploy the backend](#run-and-deploy-the-backend)
6. [Demo commands](#demo-commands)
7. [Testing](#testing)
8. [Security](#security)
9. [Cost](#cost)
10. [Repository layout](#repository-layout)
11. [Limitations and planned work](#limitations-and-planned-work)

---

## Architecture

```mermaid
flowchart LR
    subgraph Pipeline["Alert pipeline (event-driven)"]
        EB["EventBridge rule<br/>every 5 min (off by default)"] --> ING["Lambda<br/>hydroguard-ingestion"]
        DEMO["Test / demo injection<br/>(direct invoke)"] -.-> ING
        ING -->|PutItem| R[("DynamoDB<br/>readings")]
        R -->|Stream: INSERT| EVAL["Lambda<br/>hydroguard-evaluation"]
        T[("DynamoDB<br/>thresholds")] -->|GetItem| EVAL
        S[("DynamoDB<br/>subscribers")] -->|Query| EVAL
        EVAL -->|"SendEmail, one per subscriber"| SES["Amazon SES"]
        SES --> INBOX["Subscribers' inboxes"]
        EVAL -->|PutItem| A[("DynamoDB<br/>alerts")]
    end

    subgraph Dashboard["Dashboard path (staff only)"]
        U["Staff browser"] -->|HTTPS| CF["CloudFront"]
        CF -->|OAC| S3[("S3, private<br/>HTML / JS / CSS")]
        U -->|"Sign in: code + PKCE"| COG["Cognito<br/>hosted UI"]
        U -->|"ID token"| APIGW["API Gateway REST<br/>Cognito authoriser"]
        APIGW --> API["Lambda<br/>hydroguard-api"]
        API -->|Query| R
        API -->|Query| A
        API -->|"GetItem / UpdateItem"| T
    end

    subgraph Cost["Cost guards"]
        BUD["AWS Budgets<br/>strict budget"]
        ALARM["CloudWatch billing alarm<br/>+ SNS email (us-east-1)"]
    end
```

**Alert pipeline.**
1. Every 5 minutes, or on demand for tests and the demo, the **ingestion Lambda** produces a reading for the one monitoring point (`MP-01`). Readings come from a seeded simulation: a normal level around 2.5 m, with one scripted rise above the threshold every hour.
2. It validates the reading and stores it in DynamoDB. A missing or non-numeric value is logged and rejected.
3. The new item appears on the **DynamoDB stream**, which starts the **evaluation Lambda**.
4. That Lambda compares the level with the current threshold, using one rule: `level >= threshold` is a breach.
5. On a breach it reads the opted-in subscribers and sends **one SES email per subscriber**. If SES rejects one address, it logs that and still alerts everyone else.
6. Finally it writes an **alert record**: send time, SES message IDs, and counts per channel and error code. The record never holds addresses.

**Dashboard path.** The dashboard is plain HTML, CSS and JavaScript with no build step and no third-party scripts.
- **Hosting:** the files sit in a private S3 bucket that only CloudFront can read (Origin Access Control); HTTPS only.
- **Sign-in:** staff sign in on the Cognito hosted UI (authorization code with PKCE).
- **API calls:** the page calls API Gateway with the Cognito **ID token**. API Gateway rejects missing, malformed or expired tokens before any code runs. The API Lambda then checks the `cognito:groups` claim: **responders** may read and change the threshold, **viewers** may only read.

**Who is who.** Residents never get accounts: they are rows in the `subscribers` table, added only with their consent.
Only staff sign in. Email is the only alert channel built; SMS is in the design only (see [Limitations](#limitations-and-planned-work)).

## Database: tables and keys

Four DynamoDB tables (Amazon DynamoDB, **provisioned capacity** inside the Always Free allowance, encrypted at rest with the
AWS-owned key). Every table uses the monitoring point as its partition key, so one `Query` returns that point's items in
sort-key order. Timestamps are ISO 8601 text in UTC (`2026-12-15T09:00:00.000000Z`), which sorts correctly as plain text.
Water levels are stored as exact decimals (`Decimal` in Python), never floats.

| Table | Partition key | Sort key | Other attributes | Written by | Read by | Capacity (read / write units) |
|---|---|---|---|---|---|---|
| `hydroguard-readings` | `location_id` | `timestamp` | `level_m`, `written_at` | ingestion | evaluation (stream), API | 3 / 3, **stream on (new image)** |
| `hydroguard-thresholds` | `location_id` | none | `limit_m`, `last_changed`, `changed_by` (Cognito user id, never an email) | Terraform (seed 4.00), API | evaluation, API | 2 / 1 |
| `hydroguard-alerts` | `location_id` | `reading_timestamp` | `level_m`, `threshold_m`, `sent_at`, `message_ids`, `attempted_count`, `accepted_count`, `by_channel`, `skipped`, `failure_codes`, `test_mode` | evaluation | API | 3 / 2 |
| `hydroguard-subscribers` | `location_id` | `contact` | `channel` (`email` / `sms`), `audience` (`resident` / `staff`), `opted_in_at`, `status` (`active` / `opted_out`) | `scripts/add_subscribers.sh` | **evaluation only** | 2 / 1 |

The alert record is keyed by the reading it answers, so a repeated stream delivery finds the existing record and
sends nothing twice. The subscribers table holds the **only personal data** in the system, and only the evaluation Lambda's IAM
role can read it. No API method returns it.

## The statistics API

REST API (Amazon API Gateway, Regional, stage `v1`). Every method needs a Cognito **ID token** in the `Authorization`
header (sent as is, no `Bearer` prefix). Responses are JSON; levels are strings with two decimals so `4.00` stays `4.00`.

| Method and path | Who | Returns |
|---|---|---|
| `GET /readings/latest` | responders, viewers | the newest reading, the threshold, and its **status** |
| `GET /readings?limit=N` | responders, viewers | the newest N readings (1 to 288; default 48), newest first |
| `GET /readings?hours=H&limit=N` | responders, viewers | only readings from the last H hours (1 to 24): what the 24-hour chart uses |
| `GET /alerts?limit=N` | responders, viewers | alert history (counts only, no addresses) |
| `GET /threshold` | responders, viewers | the current threshold and the allowed range |
| `PUT /threshold` body `{"limit_m": 4.50}` | **responders only** | sets the threshold. It must be a number greater than 0 with at most 2 decimals, between 0.50 and 10.00 (configurable), so a typo such as 400 cannot switch alerts off. Viewers get 403 |

The main statistic the dashboard shows is `GET /readings/latest`:

```json
{
  "reading": { "timestamp": "2026-12-15T09:00:00.000000Z", "level_m": "4.50", "written_at": "2026-12-15T09:00:00.104512Z" },
  "threshold_m": "4.00",
  "status": "breach",
  "last_status": "breach",
  "age_seconds": 42,
  "stale_after_minutes": 15
}
```

`status` is one of:
- **`breach`**: at or above the threshold.
- **`normal`**: below the threshold.
- **`stale`**: the newest reading is older than `stale_after_minutes`, so the dashboard warns instead of claiming "Normal". `last_status` still tells you what that old reading was.
- **`no_data`**: no readings yet.

Errors are short JSON objects. `401` means no, malformed or expired token (from API Gateway). `403` means your group may not do this. `400` explains which input was rejected.

Limits: 5 requests per second (burst 10) for the whole API, and 1 per second (burst 2) for `PUT /threshold`. CORS allows only the
dashboard's own CloudFront address.

Example call from a terminal (a signed-in test user; the token is never printed):
```bash
scripts/s01_token.sh save      # asks for a test user's email and password (hidden) and saves the ID token, mode 600
scripts/demo_backend.sh        # calls GET /readings and /readings/latest and compares the answers with DynamoDB
```

## How the backend reads DynamoDB

The API Lambda (`src/api/handler.py`) only coordinates. All DynamoDB access goes through one class, `Repository`
(`src/common/repository.py`), so the rules live in one place and unit tests can replace it.

**`GET /readings/latest`**
1. API Gateway validates the ID token, then calls the Lambda with the token's claims.
2. `AccessGuard` reads `cognito:groups`. Responders and viewers may read; anyone else gets 403.
3. `Repository.latest_reading()` runs one `Query` with `KeyConditionExpression: location_id = :loc`, `ScanIndexForward=False` (newest first), `Limit=1` and `ConsistentRead=True`. That is one read of one small item.
4. `Repository.get_threshold_item()` runs `GetItem` on the thresholds table (key `location_id`).
5. `ThresholdEvaluator.is_breach(level, threshold)` applies `level >= threshold`. This is the same function the evaluation Lambda uses, so the dashboard and the emails can never disagree.
6. The handler works out the age from the reading's timestamp. Older than the stale limit gives `stale`. The JSON is built from an allow-list of fields, and a final check refuses to send anything that looks like an email address or phone number.

**`GET /readings?hours=24`**
- `Repository.list_readings()` runs a `Query` with `location_id = :loc AND timestamp >= :since`, where `since` is now minus 24 hours by the **server's** clock. It is newest first, up to 288 items, and eventually consistent (half the read cost; the newest reading may take about a second to appear).
- Because timestamps sort as text, this is a range read on the sort key: no scan and no index.

**`GET /alerts`**: a `Query` on the alerts table, newest first.

**`PUT /threshold`**: `UpdateItem` sets `limit_m`, `last_changed` and `changed_by` (the user's Cognito `sub`). The old and new values are logged.

The API Lambda's IAM role allows exactly `dynamodb:Query` on readings and alerts and `dynamodb:GetItem` and `dynamodb:UpdateItem` on
thresholds. It has no access to subscribers and no SES permission. A unit test checks this against the Terraform code.

## Run and deploy the backend

### Prerequisites
Linux or macOS with bash, Git, Python 3.13, Terraform 1.10 or newer (1.17.2 was used), AWS CLI v2, and Node.js (optional,
for the dashboard unit tests). An AWS account where you can create the resources below. Use short-lived sign-in (for
example IAM Identity Center with `aws sso login`), never long-lived access keys.

### 1. Unit tests (no AWS needed)
```bash
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
scripts/run_tests.sh                     # expect: 656 passed in the private repository, 603 in the public copy
```

### 2. Sign in
```bash
aws sso login --profile <your-profile> && export AWS_PROFILE=<your-profile>
aws ses get-send-quota --region af-south-1     # a new account is in the SES sandbox: 200 emails a day, 1 per second
```
Enable *Receive CloudWatch billing alerts* once in Billing preferences (the billing alarm needs it).

### 3. State bucket (once)
```bash
cd bootstrap && terraform init && terraform apply        # prints state_bucket
cd ../infra
cp backend.hcl.example backend.hcl                       # put the bucket name in it      (git-ignored)
cp secrets.auto.tfvars.example secrets.auto.tfvars       # sender and notification email (git-ignored)
```

### 4. Deploy
```bash
terraform init -backend-config=backend.hcl
terraform fmt -recursive && terraform validate
terraform plan -target=module.dashboard -out=stage1.tfplan && terraform apply stage1.tfplan   # first time: CloudFront first
terraform plan -out=stage2.tfplan && terraform apply stage2.tfplan                            # everything else
terraform plan                                                                                # expect: No changes
```
Then confirm the two emails AWS sends: the SES sender verification and the SNS billing-alarm subscription.
The 5-minute schedule stays **off** (`schedule_enabled = false`) so nothing runs, or costs anything, until you need it.

### 5. People
```bash
# subscribers.local.csv (git-ignored):  someone@example.com,email,resident   (only with their consent)
scripts/add_subscribers.sh          # prints counts only; each address must click its SES verification link (sandbox)
# staff.local.csv (git-ignored):        someone@example.com,responders     (or viewers)
scripts/create_staff_user.sh        # no email is sent; passwords go to a private git-ignored file, never the screen
```

### 6. Turn the schedule on only for a test
```bash
terraform apply -var schedule_enabled=true      # 5-minute readings; one scripted breach an hour = one email per subscriber
terraform apply                                 # back off (the default)
```

### Tear down
`docs/TEARDOWN.md`: remove subscribers (their SES identities are not in Terraform), `terraform destroy`, then the state bucket.

## Demo commands
```bash
scripts/demo_trigger.sh --clear     # a normal reading (2.50 m): dashboard shows Normal, no email
scripts/demo_trigger.sh             # a breach (threshold + 0.50 m): alert email + DANGER on the dashboard + alert history
scripts/demo_trigger.sh --level 4.80
scripts/s01_token.sh save && scripts/demo_backend.sh     # DynamoDB vs API, row by row
```
Neither script changes infrastructure or the schedule; both print counts only, never an address.

## Testing

| Kind | Command | What it covers |
|---|---|---|
| Unit (offline) | `scripts/run_tests.sh` | 656 tests in the private repository, 603 in the public copy: logic, IAM scoping read from the Terraform, the dashboard (in Node), the scripts, that no contact can reach a log, record or API response |
| Integration (real AWS, sends real sandbox emails) | `HYDROGUARD_INTEGRATION=1 pytest tests/integration -v -s` | the project report's tests F-02 to F-09, R-02, S-01, S-03 |
| Measured tests | `scripts/p_latency.sh p01\|p02`, `scripts/r01_run.sh`, `scripts/k_checks.sh`, `scripts/s01_token.sh` | alert latency, the 72-hour reliability run, free-tier usage, expired tokens |

The full private repository has 656 unit tests, which all passed on 15 December 2026; the public copy has 603, because the 53 tests of the private-only export tooling are excluded. The suite passed again that day at about 16:04 (18.73 s) and 18:21 (15.83 s) East Africa Time. The integration suite
(`HYDROGUARD_INTEGRATION=1 pytest tests/integration -v -s`) last ran on 15 December 2026 at about 16:08: 25 collected, 24 passed,
1 skipped (F-01), in 105.81 s.

Results are recorded in `docs/TRACEABILITY.md` (requirement to code to test, and the results table), `docs/CHANGELOG.md` and the scrubbed evidence files in `docs/evidence/` (P-01 timings, K-02 result, security evidence; the account ID is replaced by 111111111111). Not run: R-01, P-02, P-03, U-01, C-01, S-07, S-08.

## Security
- One least-privilege IAM role per Lambda. Only the evaluation function can read subscribers or send email.
- No secrets in the repository. Email addresses live only in git-ignored local files and in DynamoDB. There are no AWS access keys anywhere: the prepared CI uses GitHub OIDC.
- S3 is fully private (Block Public Access, CloudFront-only via OAC). HTTPS only, with HTTP redirected. Strict Content-Security-Policy and security headers.
- Encryption at rest everywhere with AWS-managed or AWS-owned keys (customer-managed KMS keys were excluded to keep the cost at $0).
- Full review, including open items (MFA off, default CloudFront certificate, email authentication): `docs/SECURITY_REVIEW.md`.

## Cost
The design target was **$0.00 a month**. Lambda, DynamoDB (provisioned, 17 of the 25 free read and write units in use), CloudWatch
(7-day logs), Cognito (under 10,000 monthly users), CloudFront and AWS Budgets all stay inside their free allowances at
this project's volume.

**The exception is email.** Amazon SES no longer has a free tier for new accounts: about **$0.16 per 1,000 emails** on the
Essentials plan. A test month of a few hundred emails costs a few cents. The measured bill on 15 December 2026 was **$0.01 month to
date, all SES**, with a $0.04 forecast (K-01), so the $0.00 target (NFR-08) is not met (D-16). Other small items whose Cape Town prices could not be confirmed (API Gateway calls, S3 requests) are
fractions of a cent at this volume.

Cost guards: an AWS Budgets monthly budget of $0.01 (any charge triggers it) and a CloudWatch estimated-charges alarm at $1, both with email. Keep the schedule off when not
testing. Details and sources: `docs/COSTS.md`.

## Repository layout
```
src/            Lambda code: ingestion/, evaluation/, api/, common/ (Repository, ThresholdEvaluator, AlertService, AccessGuard ...)
dashboard/      the static dashboard (index.html, app.js, style.css); config.js is generated by Terraform
infra/          Terraform: modules data, ingestion, alerting, auth, api, dashboard, site_content, cost
bootstrap/      Terraform for the state bucket (run once by hand)
ci/             Terraform for the GitHub OIDC roles (prepared, not applied)
.github/        workflows: ci.yml (checks + read-only plan), deploy.yml (manual apply)
scripts/        admin, demo and measured-test scripts (all print counts, never addresses)
tests/          unit/ (offline) and integration/ (real AWS)
docs/           design record: deviations, traceability, security review, costs, CI setup
```

## Limitations and planned work
- **Simulated data, one monitoring point.** Real sensors, more points and a CAP feed are future work.
- **Email only.** The SMS channel is designed but not built: SMS has no free tier, and Kenyan sender-ID registration rules apply.
- **SES sandbox.** At most 200 emails a day, and only to verified addresses.
- **Spam folder.** Alert emails can land in Spam because the sender is a single email address, not a verified domain with DKIM. A verified domain is planned.
- **Health monitoring is passive.** The dashboard flags stale data, but there is no automatic alarm yet when readings stop. Alert escalation is also design-only.
- **Hardening that costs money was left out:** WAF, MFA by SMS, a custom domain and certificate, access logs. The full list is in `docs/IMPLEMENTED_VS_PLANNED.md` and `docs/SECURITY_REVIEW.md`.
- **Every deviation from the project report**, with its reason, is in `docs/DEVIATIONS.md`.
