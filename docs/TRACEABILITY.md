# Traceability (requirement → code → Terraform → test)

Increments 1 to 3. Status as of 14 December 2026.
"Unit" = `tests/unit`, "Int" = `tests/integration` (needs a deployed stack).

| Req | Code | Terraform | Tests |
|---|---|---|---|
| FR-01 | `ingestion/handler.py` (scheduled branch) | `modules/ingestion` `aws_cloudwatch_event_rule.schedule`, `_target`, `_permission` | Unit `test_ingestion_handler`; Int F-01 (`HG_F01_START`) |
| FR-02 | `ingestion/simulation.py` | – | Unit `test_simulation` (864 cycles → 72 breaches, 0 false) |
| FR-03 | `ingestion/handler.py` (`inject`), `common/reading.py` | rule target has no `input` | Unit `test_ingestion_handler`; Int F-02..F-04 |
| FR-04 | `common/repository.py` `put_reading` | `modules/data` `aws_dynamodb_table.readings` | Unit `test_repository`; Int F-02 |
| FR-05 | `common/reading.py`, `ingestion/handler.py` | – | Unit; Int F-09 |
| FR-06 | `common/threshold_evaluator.py`, `evaluation/handler.py` | `modules/alerting` event source mapping | Unit `test_threshold_evaluator`, `test_evaluation_handler`; Int F-02..F-04 |
| FR-07 | `common/alert_service.py`, `common/notification.py` | `modules/alerting` Lambda, `aws_ses_email_identity`, IAM `ses:SendEmail` | Unit `test_alert_service`, `test_email_channel`; Int F-03/F-04 |
| FR-08 | `AlertService.build_message` | `TEST_MODE` env var | Unit `test_f05_message_has_all_fields_and_test_label`; F-05 manual |
| FR-09 | `common/alert_record.py`, `Repository.put_alert` | `aws_dynamodb_table.alerts` | Unit; Int F-06 |
| FR-10..FR-14 | Increment 2 | | |
| NFR-01 / NFR-02 | `alert_latency` log line (`AlertService`) | – | P-01/P-02 scripts in Increment 3 |
| NFR-04 | simulation + idempotent ingestion | `schedule_enabled` | R-01 support in Increment 3 |
| NFR-05 | `AlertService.dispatch`, `EmailChannel` | – | Unit `test_r02_*`; Int R-02 (`HG_R02_EXPECTED_FAILURES=1`) |
| NFR-08 / NFR-09 | – | `modules/cost` (budget, alarm); provisioned DynamoDB; 7-day log retention | Unit `test_terraform_guardrails`; K-01/K-02 manual |
| NFR-10 | – | one role per Lambda in `modules/ingestion`, `modules/alerting` | S-02 review (Inc 3) |
| NFR-12 | – | no CMK; DynamoDB default; S3 SSE-S3 (state bucket) | S-04 |
| NFR-15 | all `.tf` | `bootstrap/`, `infra/` | Checkov in Increment 3; sender-address exception D-11 |
| NFR-17 | `AlertService` (counts only), `logging_util` rules | only the evaluation role can `Query` subscribers | Unit `test_no_contact_ever_reaches_logs_or_the_record`; Int F-06 |
| (defect) 2026-11-30 | `common/repository.py` lazy table lookup | none | Unit `test_lambda_environment` (handlers built with only Terraform's environment); see `docs/CHANGELOG.md` |
| NFR-10 (SES) | - | `modules/alerting` `ses:SendEmail` on `identity/*` + `ses:FromAddress` condition (D-23) | Unit `test_terraform_guardrails` (wildcard checker); S-02 review in Increment 3 |
| (defect) 2026-11-30 | `common/alert_service.py` `failure_codes` | evaluation role SES resource | Unit `test_failure_codes_*`; Int F-03/F-04 print codes |
## Verified on real AWS (Increment 1, 2026-12-01)
| Test | Result | Note |
|---|---|---|
| F-02, F-03, F-04, F-06, F-09, boundary cases | Pass | |
| R-02 | Pass | 3 attempted, 2 accepted, record written |
| F-01 | Pass on rerun | first attempt counted 11: schedule enabled 46 s after the 10:00 tick (see CHANGELOG) |
| F-05 | Pass (manual) | all fields present; emails in Gmail Spam, not authenticated (D-25) |
| D-23 | Confirmed | 1 of 3 before the IAM change, 3 of 3 after |

## Increment 2 (applied and verified on real AWS, 2026-12-04)
| Req | Code | Terraform | Tests |
|---|---|---|---|
| FR-10 | `api/handler.py` (`/readings/latest`, `/readings`, `/alerts`, `/threshold`) | `modules/api` | Unit `test_api_handler`; Int F-07 |
| FR-11 | `dashboard/index.html`, `app.js`, `style.css` | `modules/site_content`, `modules/dashboard` | Unit `test_dashboard` (Node harness); Int F-07, manual UI check |
| FR-12 | `dashboard/app.js` (code + PKCE); API Gateway authoriser | `modules/auth`; `aws_api_gateway_authorizer` (ID token, no scopes) | Unit `test_terraform_guardrails`; Int S-01 |
| FR-13 | `common/access_guard.py` | `aws_cognito_user_group` x2 | Unit `test_access_guard`, `test_api_handler`; Int S-01 |
| FR-14 | `common/threshold_policy.py`, `Repository.update_threshold`, `PUT /threshold` | thresholds table; API role `UpdateItem` | Unit `test_threshold_policy`, `test_api_handler`; Int F-08 |
| NFR-10 | one role per Lambda | `modules/api` (Query readings+alerts; GetItem+UpdateItem thresholds) | Unit `test_api_lambda_role_has_exactly_the_agreed_permissions` |
| NFR-11 | – | `modules/dashboard` (Block Public Access, OAC, redirect-to-https) | Unit guard tests; Int S-03 |
| NFR-12 | – | SSE-S3 on the dashboard bucket; Cognito/API have none to set | Int S-03 |
| NFR-13 | – | `aws_api_gateway_method_settings` (stage + `threshold/PUT`) | Unit guard test; S-05 review |
| NFR-17 | `api/handler.py` allow-lists + contact scan; API role has no subscribers/SES | – | Unit `test_nfr17_*`; Int `test_nfr17_no_api_response_contains_a_contact` |
| (env drift) | – | `terraform_env("api")` | Unit `test_lambda_environment` (API built with only its Terraform variables) |
| (git-ignore) | `scripts/_staff.py`, `_subscribers.py` default names | `.gitignore` | Unit `test_gitignore` |
## Verified on real AWS (Increment 2, 2026-12-04)
| Test | Result | Note |
|---|---|---|
| F-07, F-08, S-01 (automated part), S-03, NFR-17 | **Pass: 16 of 16** in `test_dashboard_layer.py` | stage 1 + stage 2 applied; CloudFront needed no verification |
| Responder and viewer UI | Pass (by hand) | viewer has no threshold control; 400, 0, 0.3, 4.123 rejected on the page; 4.00 stored with `changed_by` = Cognito sub |
| Hosted-UI prefix domain in af-south-1 | Works | was unverified |

## Increment 3 (stage A applied 2026-12-09, verified 2026-12-14; CI not applied; P-01, P-02, R-01, K-01, S-08 not run)
| Req | Code / script | Terraform / workflow | Tests |
|---|---|---|---|
| NFR-14 (CI uses OIDC, no long-lived keys) | `.github/workflows/ci.yml`, `deploy.yml` | `ci/` (OIDC provider, `gha-hydroguard-plan`, `gha-hydroguard-apply`) | Unit `test_workflows`, `test_ci_permissions`; real: first PR and a deploy, not run: CI not applied |
| NFR-15 (Terraform + Checkov on every PR) | `scripts/checkov_reasons.py` | Checkov job in `ci.yml`; skips next to each resource | Unit `test_checkov_skips`; Checkov 3.4.14: 0 failed locally |
| NFR-10 (least privilege) | - | `ci/policies.tf` | Unit `test_ci_permissions` (about 150 allow/deny cases), `scripts/verify_ci_policies.py` (AWS policy simulator) |
| S-02, S-04, S-05, S-06 | - | - | `docs/SECURITY_REVIEW.md` evidence commands |
| S-07 (Checkov on every PR) | - | `ci.yml` `checks` job | real: first PR (not run: CI not applied) |
| S-08 (ZAP) | - | - | Planned, not run |
| NFR-01 / P-01, NFR-02 / P-02 | `scripts/_p_latency.py` (reads the `alert_latency` lines) | - | Unit `test_p_latency`; real: not run |
| NFR-04 / R-01 | `scripts/_r01.py`; `SCHEDULE_UNTIL` in `ingestion/handler.py` | `schedule_until` variable (applied 9 Dec) | Unit `test_r01`, `test_ingestion_handler`; real: 72-hour run, not run |
| NFR-08, NFR-09 / K-01, K-02 | `scripts/_k_checks.py`; `docs/K_TESTS.md` | - | Unit `test_k_checks_and_ci_verify`; real: Billing console + script, not run |
| S-01 (expired token) | `scripts/_s01_token.py` | - | Unit `test_s01_token`; real: `save`, wait 61 minutes, `check` |
| FR-11 stale data (D-37), 24-hour window (D-38) | `api/handler.py`, `dashboard/app.js` | `stale_after_minutes`, `STALE_AFTER_MINUTES` | Unit `test_api_handler`, `test_dashboard`; Int `test_stale_status_*`, `test_the_24_hour_window_*`; real: 18 of 18 in `test_dashboard_layer.py` (14 Dec) |
