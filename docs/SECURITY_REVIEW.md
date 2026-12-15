# Security review (Increment 3)

Scope: everything deployed or code-complete after Increment 2 and the Increment 3 CI stack. "Verified" = I saw it run on real AWS (you did); "Built" = code and
unit tests exist, not yet applied; "Unverified" = I could not confirm it in AWS documentation or by running it. NFR-10 to NFR-17, tests S-01 to S-08.

## 1. IAM: every role and statement

| Role | Trust | Permissions (all scoped to this project's resources unless stated) | Status |
|---|---|---|---|
| `hydroguard-ingestion` | Lambda service | `logs:CreateLogStream`, `PutLogEvents` on its own log group; `dynamodb:PutItem` on **readings** | Verified |
| `hydroguard-evaluation` | Lambda service | own logs; `DescribeStream`, `GetRecords`, `GetShardIterator` on the readings stream; `ListStreams` on `*` (AWS's own stream-trigger policy has it; D-19); `GetItem` on thresholds; `GetItem`, `PutItem` on alerts; `Query` on **subscribers** (the only role that can); `ses:SendEmail` on `identity/*` in this account and Region with `ses:FromAddress` = the sender (D-23; sandbox needs recipient identities) | Verified |
| `hydroguard-api` | Lambda service | own logs; `Query` on readings and alerts; `GetItem`, `UpdateItem` on thresholds. **No subscribers, no SES, no PutItem on readings** | Verified |
| `gha-hydroguard-plan` | GitHub OIDC, 2 exact subjects | read-only Get/Describe/List on `hydroguard-*` and the state object; `GetItem` on the thresholds table only | Built |
| `gha-hydroguard-apply` | GitHub OIDC, 1 exact subject | create/change/delete `hydroguard-*` resources; `PassRole` to Lambda only; no `InvokeFunction`, no `SendEmail`, no data reads, no CI roles | Built |
| Bucket policies | n/a | dashboard: `s3:GetObject` for **this CloudFront distribution only** (OAC) + deny non-TLS; state bucket: deny non-TLS; both Block Public Access | Verified (dashboard), Built (state policy is from bootstrap, applied) |
| IAM Identity Center, Organizations, KMS | n/a | not part of this project; no role here can touch them (tested) | n/a |

Tests: `test_terraform_guardrails.py` (no unscoped wildcard, exact API-role permissions, S3 object-read exception), `test_ci_permissions.py` (about 150 allow/deny cases on
the real resource names, trust pinning, size limits, no admin), `test_lambda_environment.py` (each function runs with only its own environment). Full CI permission
detail and every wildcard: `docs/CI_PERMISSIONS.md`.

## 2. Encryption

| Data | At rest | In transit |
|---|---|---|
| DynamoDB (4 tables) | AWS-owned key (default); no customer-managed key (rule). The console shows "Owned by Amazon DynamoDB"; `DescribeTable` shows no `SSEDescription` for this default | AWS SDK calls over TLS |
| S3 dashboard and state buckets | SSE-S3 (AES256), verified by `test_s03` for the dashboard | HTTPS only: non-TLS requests are denied by bucket policy; CloudFront reads the origin through OAC over HTTPS |
| CloudWatch Logs, Lambda environment, Cognito, SES | AWS-managed defaults (not customer keys) | TLS |
| SNS billing topic | not encrypted (SNS encryption needs a KMS key; rule). Carries only alarm text | TLS |
| Viewer to CloudFront | n/a | HTTPS; HTTP is redirected (301, tested). **TLS floor: open item below** |
| Browser to API / Cognito hosted UI | n/a | HTTPS only (`execute-api` and `amazoncognito.com` endpoints) |

## 3. API throttling (NFR-13), CORS, tokens

* Stage-wide: **5 requests per second, burst 10**. `PUT /threshold`: **1 per second, burst 2**. Set in Terraform (`aws_api_gateway_method_settings`), variables `api_throttle_*`, `api_put_throttle_*`.
  The account's default limit in Cape Town is 2,500 per second with a burst of 1,250, per the API Gateway quotas page I read, so these limits are well below it. The dashboard makes
  4 calls per refresh and refreshes every 5 minutes.
* CORS: `Access-Control-Allow-Origin` is the exact CloudFront origin, never `*` (tested, including that another origin does not get echoed). The preflight `OPTIONS` methods are the only methods without the authoriser (D-27).
* Sign-in: Cognito hosted UI, authorization code with **PKCE (S256)**, a random `state` that is checked, an exact redirect URI, no client secret (a static page cannot keep one), scope `openid` only.
* Token: the **ID token** (60 minutes) is sent as the raw `Authorization` header and validated by API Gateway's Cognito authoriser (signature, expiry, audience). It is kept in `sessionStorage`
  (gone when the tab closes) and is readable by JavaScript on the page; the defences are a strict Content-Security-Policy (`script-src 'self'`, no inline scripts, no third-party scripts), no `innerHTML`
  anywhere (tested), and `frame-ancestors 'none'`. The refresh token Cognito returns is ignored by the page.
* Missing, malformed and forged-expired tokens: 401 at API Gateway, tested (S-01). Viewers get 403 on `PUT` (tested). A real expired token: manual check, `scripts/s01_token.sh`.

## 4. Open items (what is NOT fully secure, and why)

| # | Item | Why it is open | What would close it |
|---|---|---|---|
| 1 | **MFA is off** | SMS MFA is a paid service (excluded); TOTP is free but adds enrolment steps | turn on optional TOTP MFA for responders (planned) |
| 2 | **`enable_test_auth_flow = true`** (`ALLOW_ADMIN_USER_PASSWORD_AUTH`) | needed by the integration tests and the S-01 helper. Not a public sign-in path: `AdminInitiateAuth` needs AWS admin credentials | set it to false after final testing (section 6) |
| 3 | **CloudFront default-certificate TLS floor** | with the default `*.cloudfront.net` certificate you cannot pick the minimum TLS version (as I recall the floor is TLS 1.0; **unverified this session**); a custom certificate needs ACM and a custom domain (excluded) | custom domain + certificate (planned, not built) |
| 4 | `execute-api` endpoint TLS policy | **unverified**: I did not confirm the minimum TLS version of the default API endpoint | check the API's security policy in the console |
| 5 | **Revoked access lasts up to 60 minutes** | the API validates the token's signature and expiry, not a revocation list (as I understand the Cognito authoriser; **unverified**). Group changes apply when the token is reissued. The authoriser also caches a token's result (default 300 seconds) | disable the user, and for urgent cases accept the 60 minutes or add a Lambda authoriser (planned) |
| 6 | **CI apply role can grant `hydroguard-*` roles any permission** | `PutRolePolicy` is needed; no permissions boundary yet (CI_PERMISSIONS.md, residual risk 1) | permissions boundary (planned) |
| 7 | **SES identity wildcard** (CI role and the evaluation role) | the sender is an arbitrary address and the sandbox checks recipient identities (D-23) | narrow the evaluation role after leaving the sandbox; use a domain identity |
| 8 | **No WAF, no access logs, no PITR, 7-day logs** | cost (the $0 target); see the Checkov table in DEVIATIONS.md | production hardening list |
| 9 | **Alert emails fail SPF/DKIM alignment (D-25)** | single-address sender identity | verified domain, Easy DKIM, custom MAIL FROM (planned) |
| 10 | **GitHub Actions pinned by version tag, not commit SHA** | I cannot look up SHAs offline; only GitHub, HashiCorp and AWS actions are used | pin to SHAs with Dependabot |
| 11 | **Contacts and the Kenya Data Protection Act** | subscribers opt in by an administrator's attestation (`add_subscribers.sh`); opt-out is `status = opted_out` set by an administrator; no retention schedule or data-subject request process | self-service opt-out and a retention policy (planned) |
| 12 | Approval gate depends on your GitHub plan | required reviewers on private repos may not exist on your plan | CI_SETUP.md |

## 5. Built versus planned

| Built and verified | Built, awaiting apply or first run | Planned (design only) |
|---|---|---|
| ingestion, evaluation, alerting, tables, SES (sandbox), strict budget + billing alarm; Cognito, API, CloudFront dashboard, threshold control, 401/403 behaviour | stale-data indicator, real 24-hour chart, `schedule_until` stop, CI stack and workflows, P/R/K/S-01 scripts | SMS channel, alert escalation, missing-reading alarm, MFA, permissions boundary, verified sending domain, WAF/logging for production, custom domain and TLS floor |

## 6. Turning the test sign-in flow off (after final testing)

1. In `infra/variables.tf`, change the default of `enable_test_auth_flow` from `true` to `false` (the variable is the only place that sets it).
2. Open a pull request. CI's plan must show exactly **1 in-place change**: `module.auth.aws_cognito_user_pool_client.dashboard` (`explicit_auth_flows` loses `ALLOW_ADMIN_USER_PASSWORD_AUTH`).
3. Merge, then run `deploy` (type `APPLY`, approve).
4. Check: `aws cognito-idp describe-user-pool-client --user-pool-id "$(terraform -chdir=infra output -raw user_pool_id)" --client-id "$(terraform -chdir=infra output -raw app_client_id)" --query UserPoolClient.ExplicitAuthFlows`
   Expected: `["ALLOW_REFRESH_TOKEN_AUTH"]`. The hosted-UI sign-in must still work (sign in once by hand).
5. Afterwards the integration tests and `s01_token.sh save` cannot sign in; to run them again do a local `terraform apply -var enable_test_auth_flow=true`, test, then re-apply with the default. CI always uses the default, so CI's next deploy turns it off again.

## 7. Evidence commands (read-only, free)

```bash
for r in ingestion evaluation api; do aws iam list-role-policies --role-name hydroguard-$r; aws iam get-role-policy --role-name hydroguard-$r --policy-name least-privilege; done   # S-02
aws apigateway get-stage --rest-api-id "$(terraform -chdir=infra output -raw api_url | cut -d/ -f3 | cut -d. -f1)" --stage-name v1 --query methodSettings   # S-05
aws s3api get-bucket-encryption --bucket "$(terraform -chdir=infra output -raw dashboard_bucket)"; aws s3api get-public-access-block --bucket "$(terraform -chdir=infra output -raw dashboard_bucket)"   # S-03/S-04
aws dynamodb describe-table --table-name hydroguard-subscribers --query 'Table.[BillingModeSummary,ProvisionedThroughput]'                                # S-04
aws lambda get-function-configuration --function-name hydroguard-evaluation --query 'Environment.Variables|keys(@)'                                       # names only, not values
git log -p -S AKIA --all | head ; git grep -nI -e "AKIA" -e "aws_secret" || echo "no access keys in the repository"                                         # S-06
```

## Results (evidence run 15 December 2026; same as the report, Table 5.12)

| Test | Result | Evidence |
|---|---|---|
| S-01 | Pass | Integration tests (14 Dec 2026): 401 for missing, malformed and forged-expired tokens on four read paths, 403 for a viewer's `PUT`, user without a group refused, CORS pinned, no contact in any response. A real token saved on 14 Dec was refused with 401 on 15 Dec |
| S-02 | Pass (two documented wildcards, D-19, D-23) | Ingestion: `PutItem` on readings only. API: `Query` on readings and alerts, `GetItem`/`UpdateItem` on thresholds, no subscribers or SES. Evaluation: stream read, `ListStreams` on `*`, `GetItem` on thresholds, `PutItem`/`GetItem` on alerts, `Query` on subscribers, `ses:SendEmail` on `identity/*` with a `ses:FromAddress` condition |
| S-03 | Pass | Integration tests (14 Dec 2026); CLI: all four Block Public Access flags true |
| S-04 | Partly verified | S3 `AES256` (SSE-S3); DynamoDB default AWS-owned key set by Terraform, console evidence not captured |
| S-05 | Pass | Stage 5 requests/s, burst 10; `PUT /threshold` 1/s, burst 2 |
| S-06 | Partly verified | No match for `(AKIA|ASIA)[A-Z0-9]{16}` in any of the 17 commits; OIDC sign-in not shown (CI not applied, no workflow logs) |
| S-07 | Not run | Checkov is configured in `ci.yml`, which was not activated; not run by the author |
| S-08 | Not run | ZAP baseline scan planned, not run |

The CLI evidence is in `docs/evidence/security-evidence-20261215.txt` (account ID replaced by 111111111111; in the public copy the raw
output of the two S-06 keyword searches is replaced by a four-line note, because it listed the private export tooling). Open item: the test
sign-in flow (`enable_test_auth_flow`) stays enabled for the demonstration and is to be switched off after submission (section 6).

