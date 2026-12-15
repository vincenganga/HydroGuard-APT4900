# Specification summary (working copy for the code)

Source of truth: the APT 4900 report, Chapters 1–4 (kept outside this repo).
This file records the IDs, keys and pass criteria the code is built against.
Where the report is being updated (see DEVIATIONS.md D-01..D-08), the
updated wording is noted.

## Functional requirements
| ID | Summary | Priority |
|---|---|---|
| FR-01 | Scheduled EventBridge rule invokes ingestion every 5 min; one reading per invocation | Must |
| FR-02 | Seeded simulation: baseline + small random variation + scripted rises across the threshold; repeatable | Must |
| FR-03 | Test injection (number, missing, non-numeric) in place of the generated reading | Must |
| FR-04 | Each valid reading stored with value, timestamp, location id | Must |
| FR-05 | Missing/non-numeric reading: logged as error, not stored/evaluated, no alert, function does not stop | Must |
| FR-06 | Compare each stored reading with the current threshold (initially 4.00 m); `>=` is a breach | Must |
| FR-07 | Every breach alerts every eligible subscriber by SES email; no alert below threshold | Must |
| FR-08 | Alert states location, reading, threshold, time; TEST label in testing (CAP-inspired, not a CAP feed) | Must |
| FR-09 | Alert history record: timestamp and SES message id (per-channel counts added, see D-03) | Must |
| FR-10 | API: latest reading, stored readings, alert history | Should |
| FR-11 | Dashboard: latest reading + status, history, alert history | Should |
| FR-12 | Cognito sign-in; every API method rejects missing/malformed/expired token | Should |
| FR-13 | Groups `responders` (view + change threshold) / `viewers` (view only) | Should |
| FR-14 | Authorised user changes the threshold; used for the next evaluation. Implementation (D-26): `PUT /threshold`, number > 0, max 2 decimals, within MIN/MAX (0.50 to 10.00 by default); `changed_by` = Cognito `sub` | Should |

## Non-functional requirements
| ID | Summary |
|---|---|
| NFR-01 | Warm latency (write → SES acceptance): median ≤ 5 s, p95 ≤ 10 s over 30 runs |
| NFR-02 | Cold latency ≤ 15 s in each of 10 runs (≥ 30 min idle) |
| NFR-03 | 100 sequential API calls: median ≤ 1 s, p95 ≤ 2 s; dashboard loads ≤ 3 s |
| NFR-04 | 72 h / 864 cycles: ≥ 99% complete, 72/72 breaches alert, 0 false alerts |
| NFR-05 | One recipient rejected by SES → others still alerted, failure logged |
| NFR-06 | SUS ≥ 68, task completion ≥ 90% (8 participants) |
| NFR-07 | 3 desktop browsers + Chrome Android; email fields readable in 3 clients |
| NFR-08 | $0.00 charges, no credits, budget + billing alarm in place and not firing (see D-16) |
| NFR-09 | Every service below 100% of its Free Tier |
| NFR-10 | One least-privilege IAM role per Lambda |
| NFR-11 | Dashboard bucket: Block Public Access on, only via CloudFront, HTTPS, HTTP redirected |
| NFR-12 | Encryption at rest for S3 and DynamoDB |
| NFR-13 | API throttling set in Terraform |
| NFR-14 | CI authenticates with OIDC, no long-lived keys |
| NFR-15 | Every resource in Terraform; Checkov on every PR (sender-address exception, D-11) |
| NFR-16 | ZAP baseline scan + manual S-01 checks |
| NFR-17 | No personal data except subscriber contacts; readable only by the alert function; never returned by an API |

## DynamoDB (Table 4.9, updated)
| Table | Partition key | Sort key | Notes |
|---|---|---|---|
| readings | `location_id` | `timestamp` (ISO 8601 UTC text) | stream, new images; `level_m` Decimal; `written_at` added (D-07) |
| thresholds | `location_id` | – | `limit_m`, `last_changed`, `changed_by` (Cognito sub, after a dashboard change); seeded 4.00 |
| alerts | `location_id` | `reading_timestamp` | send time, message ids, counts per channel, `failure_codes`; no contacts |
| subscribers | `location_id` | `contact` | `channel` email\|sms, `audience` resident\|staff, `opted_in_at`, `status` active\|opted_out (replaces `recipients`, D-01) |

## Tests and pass criteria (Table 3.2, Section 3.5)
| Test | Procedure | Pass criterion |
|---|---|---|
| F-01 | Run schedule one hour | 12 of 12 readings |
| F-02 | Inject 3.99 | No alert; reading stored |
| F-03 | Inject 4.00 | Alert sent |
| F-04 | Inject 4.01 | Alert sent |
| F-05 | Open the received email | Location, reading, threshold, time, TEST label present |
| F-06 | Check DynamoDB after F-03/F-04 | Record (timestamp + message id) for every alert |
| F-07 | Dashboard vs DynamoDB | Exact match |
| F-08 | Responder raises threshold to 4.50; inject 4.20 | No alert |
| F-09 | Inject missing and non-numeric | Logged; no crash; no alert |
| P-01 | 30 back-to-back breaches | Median ≤ 5 s; p95 ≤ 10 s (last recipient's email) |
| P-02 | 10 breaches after ≥ 30 min idle | Max ≤ 15 s |
| P-03 | 100 API calls; 10 dashboard loads | API median ≤ 1 s, p95 ≤ 2 s; load ≤ 3 s |
| R-01 | 864 cycles, breach every 12th | ≥ 99% cycles; 72/72 alerts; 0 false |
| R-02 | One unverified recipient; run a breach | All verified recipients alerted; failure logged |
| U-01 | 8 participants, 4 tasks, SUS | Mean ≥ 68; completion ≥ 90% |
| C-01 | 3 browsers + Android Chrome; 3 email clients | All tasks complete; fields readable |
| K-01 | Daily billing record | $0.00; no credits; no alarm (see D-16) |
| K-02 | Usage vs allowances | Every service < 100% |
| S-01 | Calls with no/malformed/expired token; viewer attempting change | Each rejected |
| S-02 | Review each Lambda role | No broader than the calls made |
| S-03 | Block Public Access; CloudFront-only; HTTPS + redirect | All hold |
| S-04 | Encryption settings (console + Terraform) | Enabled |
| S-05 | Throttling by configuration review (no floods) | Set in Terraform |
| S-06 | No long-lived keys in repo history or logs | None found |
| S-07 | Checkov on every PR | High findings fixed or documented |
| S-08 | ZAP baseline + manual checks | Reported as measured |
