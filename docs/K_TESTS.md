# K-01 and K-02: cost and Free Tier checks

You asked for no Cost Explorer **API** calls (each request is $0.01). Nothing in this repository calls Cost Explorer.

## K-01: the bill is $0.00, no credits, no billing alarm (manual, in the Billing console)

Do this on the same day each week and on the last day of testing; write the three numbers down.
1. **Billing and Cost Management > Bills**, month to date, grouped by service. Expected: every line $0.00 except **SES** (a few cents: it has no free tier,
   D-16). Write the SES amount down: that is the measured cost to report for NFR-08.
2. **Billing > Credits**: expected "no credits" (they expired).
3. **Billing > Free Tier** page (if your plan shows it): usage per service against the allowance.
4. **Budgets**: the strict `hydroguard-monthly-strict` budget. It **will** fire once SES reaches a cent; that is the SES cost, not a leak.
5. **CloudWatch (us-east-1) > Alarms**: `hydroguard-estimated-charges` should be OK (threshold $1 by default). Billing data lags by about a day.
Do not use the Cost Explorer *reports* inside the console as a substitute for these pages unless you are sure the console view is free: I could not verify that.

**Pass criterion (Table 3.2):** $0.00 charges, no credits used, no alarm. With SES billed this cannot hold literally; report the measured figure and
which service it came from. (If an unexpected service shows a charge, stop the schedule and tell me.)

## K-02: every service below 100% of its allowance
```bash
export AWS_PROFILE=hydroguard
scripts/k_checks.sh
```
It prints used / allowance / percent for Lambda requests and GB-seconds, DynamoDB provisioned units, CloudFront requests, CloudWatch alarms and log storage, the
SES 24-hour count, and API Gateway calls (shown for information, its free tier for this account is unverified). It only uses free read APIs: DynamoDB
`DescribeTable`, Lambda `GetFunctionConfiguration`, CloudWatch `GetMetricStatistics` and `DescribeAlarms`, Logs `DescribeLogGroups`, SES `GetSendQuota`.
(CloudWatch's free allowance for those API requests is 1,000,000 a month by my reading of its free tier; unverified, and the script makes about a dozen calls.)
Expected: every row `ok`, exit code 0.
