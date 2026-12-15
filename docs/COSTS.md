# Cost notes (checked against official AWS pages on 29 Nov 2026)

Target $0.00 (NFR-08). **It cannot be fully met: SES is billed.** Facts and
estimates below; anything unverified is marked.

| Service | What I found | Estimate for this project |
|---|---|---|
| SES | The SES pricing page lists no free tier. New accounts start on Essentials ($0.16 per 1,000 emails from 21 July 2026); à-la-carte is $0.10 per 1,000. You choose the plan in the console. | ~400–450 test emails ≈ $0.04 (à-la-carte) to $0.07 (Essentials). Billed even in the sandbox. |
| DynamoDB | Always Free: 25 WCU + 25 RCU provisioned per Region, 25 GB. Stream reads by a Lambda trigger are free. Applies only to **provisioned** tables. | Uses 7 WCU + 10 RCU: $0. |
| Lambda | 1M requests + 400,000 GB-s per month always free | ~9–10k invocations/month with the schedule on: $0. |
| CloudWatch | 5 GB logs and 10 alarms free; log groups kept 7 days | $0. |
| EventBridge rule | **Unverified**: the pricing page states a free tier only for Scheduler (14M/month). Worst case at $1/million = under $0.01/month. | ≤ $0.01 |
| SNS (billing alarm topic) | **Unverified** this session; email deliveries are expected to be a tiny volume | ≈ $0 |
| AWS Budgets | Budgets without actions are free | $0 |
| Cognito (Increment 2) | Lite/Essentials: 10,000 MAU free | $0 |
| API Gateway (Increment 2) | The page describes a 12-month free tier for new accounts; Cape Town price **unverified** | < $0.01 |
| CloudFront (Increment 2) | Always free: 1 TB + 10M requests per month (pay-as-you-go plan) | $0 |
| S3 (state + dashboard) | Cape Town price and free-tier eligibility **unverified**; tiny objects | well under $0.01/month |

**Operating rules:** keep `schedule_enabled = false` except during tests;
keep other DynamoDB tables out of this Region (shared 25-unit allowance);
the 200 emails/day sandbox cap also limits how many breaches you can run in a day.
## Measured on 15 December 2026 (K-01, Billing console)
December month to date **$0.01**, forecast **$0.04**, all of it Amazon SES (each of the 15 services listed rounds to USD 0.00 on its
own; highest Region Africa (Cape Town) USD 0.01). No credits used. **NFR-08 ($0.00) is not met: $0.01, SES only (D-16).** K-02 passed:
every service below its free allowance, highest DynamoDB read units 40% and write units 28%, CloudWatch alarms 10%
(`docs/K_TESTS.md`, `docs/evidence/k02-20261215.txt`).

**Charges not caused by HydroGuard** (the author's own Cost Explorer observation, approximate): leftover items from an earlier account
setup, multi-Region KMS keys at about $1 per month each plus EC2-related charges, cost approximately $3 in October and $2.66 in November
2026. They stopped on 27 November 2026, after they were removed and IAM Identity Center was rebuilt as single-Region with an AWS-owned key.

## Measured earlier (Increment 1, reported 2026-12-01)
December month-to-date **$0.00**, forecast **$0.04** (SES). 16 emails sent in 24 h. The old KMS and EC2
leftover charges stopped on 27 Nov. NFR-08 / K-01 ($0.00) cannot be met because SES has no free tier;
report the measured SES cost once billing data catches up.

## Increment 2 findings (official AWS pages, checked 2 Dec 2026)
| Service | What I found | Not verified |
|---|---|---|
| Cognito | User pools Lite and Essentials include **10,000 free monthly active users, no expiry**. We use ESSENTIALS (the default for new pools), no Plus, no advanced security, MFA off. Hosted UI is available on every tier. The prefix-domain page lists no charge. | Whether a prefix domain works in af-south-1: the docs give the format `<prefix>.auth.<region>.amazoncognito.com` and I found no exclusion, but no page names af-south-1 for hosted UI. The apply will show it. |
| API Gateway REST | Available in af-south-1 (endpoints page). US East price **$3.50 per million calls**; a 12-month new-customer free tier is described, but I am not relying on it because the account is on the paid plan. | The Cape Town per-call price. |
| CloudFront | Pay-as-you-go always-free: 1 TB out and 10M requests per month. No flat-rate plan. `PriceClass_100` excludes Africa; `PriceClass_200` adds South Africa and Kenya. | Price of a response-headers policy (I expect no charge). |
| S3 | Tiny objects; requests are fractions of a cent. | The Cape Town storage and request prices, and whether any free tier applies to this account. |

**API cost to watch.** Each dashboard refresh is 4 calls. At the US rate 1,000 calls is about $0.0035.
A tab left open refreshing every minute would be ~5,800 calls a day (about 2 cents a day), which is why the
dashboard now refreshes every 5 minutes and only while visible (D-34). Close dashboard tabs when you are
not testing.

**DynamoDB.** The API adds reads on the provisioned tables (3 RCU readings, 3 RCU alerts, 2 RCU
thresholds). P-03 (100 sequential calls) can be throttled; the API then returns 503 and the dashboard
retries. If that happens, raising read capacity is free up to the 25-unit allowance (14 of 25 RCU unused).
## Increment 2 results (verified on real AWS, 2026-12-04)
The Cognito hosted-UI prefix domain works in af-south-1 and CloudFront needed no account verification. The Cognito, API Gateway, CloudFront and S3 line items
should still be read in the Billing console after a day (K-01, `docs/K_TESTS.md`): the Cape Town API Gateway and S3 prices remain unverified.

## Increment 3 (checked 2026-12-04)
| Item | What I found | Estimate |
|---|---|---|
| GitHub Actions (private repo) | Free plan: 2,000 included Linux minutes a month; Linux is 1x; overage is billed (the per-minute price varies between GitHub's pages: $0.006 and $0.008 seen, and a third-party article mentions further 2026 changes: unverified) | about 100 minutes a month: inside the allowance. Set the spending limit to $0 |
| GitHub artifacts | the saved plan is kept 1 day | negligible |
| IAM OIDC provider, roles, policies | no charge | $0 |
| P-01 + P-02 | about 120 emails (3 subscribers x 40 breaches) | about $0.019 on Essentials ($0.16 per 1,000), $0.012 on pay-as-you-go |
| R-01 | about 216 emails over 3 days (72 breaches x 3) | about $0.035 on Essentials |
| Extra DynamoDB reads from the dashboard | inside the provisioned allowance | $0 |
| Checkov, ZAP | run on GitHub's runner / your machine | $0 |
| `ci/` and CI use of the state bucket | a few GET/PUT requests per run | well under $0.01 |

The test emails are the only new cost, and they go on the SES line that already means NFR-08 cannot read $0.00 (D-16).
