# Implemented vs planned

Status as of **15 December 2026**. "Verified" = run against real AWS. "Built" = code and Terraform
exist and the unit tests pass locally, not applied or not run on AWS. Increments 1 and 2 are verified on real AWS (2026-12-01 and 2026-12-04).
Increment 3 stage A was applied on 2026-12-09 and verified on 2026-12-14; P-01, K-01, K-02 and the security evidence were run on 2026-12-15; the CI stack and workflows are not applied.
Not run: R-01, P-02, P-03, S-07, S-08, U-01, C-01 (and NFR-02, NFR-03, NFR-04, NFR-06, NFR-07, NFR-16 are therefore untested); NFR-14 is not shown.

| Feature | Status | Notes |
|---|---|---|
| Cost guards: Budget (notify only), billing alarm + SNS topic (us-east-1) | **Verified on real AWS** | SNS topic is an addition (D-10) |
| Four DynamoDB tables incl. `subscribers` | **Verified on real AWS** | provisioned capacity, default encryption |
| Simulation, ingestion (FR-01..FR-05) | **Verified on real AWS** | schedule off by default (D-08) |
| Evaluation, `ThresholdEvaluator`, `AlertService`, `AlertRecord` | **Verified on real AWS** | stream retry/age limits (D-12) |
| Email alerts through SES API (v1 `SendEmail`) | **Verified on real AWS** | sandbox pacing + bounded throttle retries (D-14) |
| Opt-in subscriber filtering (active, opted-in, email only) | Built | unit-tested (D-15) |
| `NotificationChannel` interface, `EmailChannel` | Built | |
| `SmsChannel` | **Design only** – unwired stub, docstring only | No SMS, SNS-SMS or End User Messaging resources or permissions. Cost (no free tier) and Kenya sender-ID registration |
| Subscriber scripts (add/remove) | Built | contacts from a git-ignored file |
| API Gateway REST, API Lambda, `AccessGuard`, threshold validation (FR-10..FR-14) | **Verified on real AWS** | Cognito authoriser (ID token, no scopes), throttling in Terraform |
| Cognito (staff only, `responders`/`viewers`), hosted UI + PKCE | **Verified on real AWS** | residents have no accounts (D-02) |
| S3 + CloudFront (OAC) hosting, plain HTML/JS dashboard, `config.js` from Terraform | **Verified on real AWS** | staged apply, hosting first |
| GitHub Actions OIDC, Checkov, throttling, IAM review | Throttling verified (Inc 2); OIDC and Checkov **built, not applied**; IAM review written | |
| P/R/K test scripts, ZAP notes | P-01 and K-02 **run 15 Dec (Pass)**; R-01 and P-02 **not run**; ZAP scan **not run** | |
| **Alert escalation** (e.g. re-alert or notify a second tier if unacknowledged) | **Design only** | not built; no queues |
| **Health monitoring** (alarm when no reading arrives) | **Design only** | not built |
| Retry handling | Partial | bounded in-function retries for SES throttling only; no queues or dead-letter queues |
| Residents self-registering / opting out through the system | Design only | opt-out is `status = opted_out`, set by an administrator |
| CAP feed, multi-point, real IoT input, alert cool-down | Out of scope | Section 1.6 |
| Verified sending domain (Easy DKIM, custom MAIL FROM) so alert emails are authenticated and stop landing in spam (D-25) | **Planned, not built** | needs a domain; a single-address identity cannot be DKIM-aligned |
| Dashboard load test (P-03), ZAP baseline (S-08), CI/CD with OIDC + Checkov | P-03 and S-08 **not run**; CI/CD **built, not applied** | |
| Stale-data indicator on the dashboard (D-37) | **Applied 9 Dec; verified on real AWS 14 Dec (again 15 Dec)** | passive: shows only when someone looks; `test_dashboard_layer.py` 18 of 18 (14 and 15 Dec) |
| **Active alarm when no reading arrives** (health monitoring) | **Design only** | would need a CloudWatch alarm on a missing-data metric plus a notification path |
| Real 24-hour chart window (D-38) | **Applied 9 Dec; verified on real AWS 14 Dec (again 15 Dec)** | `test_dashboard_layer.py` 18 of 18 (14 and 15 Dec) |
| GitHub Actions with OIDC, Checkov, manual gated deploy (D-41, D-42) | **Built (Inc 3), not applied** | needs the `ci/` stack applied by hand and GitHub settings (CI_SETUP.md) |
| P-01, P-02, R-01, K-02 scripts; S-01 expired-token helper | **P-01, K-02 and the S-01 expired-token check run on real AWS 15 Dec (Pass); P-02 and R-01 not run** | P/R/K results are measured on real AWS; R-01's `schedule_until` backstop applied 9 Dec |
| ZAP baseline scan (S-08) | **Planned, not run** | |
| Monthly cost K-01 (NFR-08) | **Not met: $0.01 in December 2026, SES only** (Billing console, 15 Dec) | the $0.00 target is kept as written (D-16) |
| `demo_trigger.sh`, `demo_backend.sh` (D-47) | **Verified on real AWS 14 Dec** | breach → 3 of 3 emails → dashboard DANGER + alert row; DynamoDB vs API 5 of 5 rows MATCH |
| Permissions boundary for the CI apply role | **Planned, not built** | CI_PERMISSIONS.md residual risk 1 |
| MFA, custom domain + TLS floor, WAF, production logging | **Planned, not built** | SECURITY_REVIEW.md open items |
