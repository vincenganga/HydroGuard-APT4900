"""One source of truth for every Checkov skip: ID -> (what it checks, reason, category).
The same text is written into the Terraform (#checkov:skip=ID:reason, next to the resource) and into
docs/DEVIATIONS.md. tests/unit/test_checkov_skips.py keeps the code and the document in step."""

COST = "$0 target"
RULE = "project rule"
DESIGN = "design choice"

REASONS = {
    "CKV2_AWS_16": ("DynamoDB auto scaling", "fixed small provisioned capacity inside the Always Free allowance; auto scaling adds CloudWatch alarms and unbounded capacity (cost)", COST),
    "CKV2_AWS_29": ("API Gateway behind a WAF", "WAF is a paid service excluded by the project rules; the API is Cognito-protected and throttled", RULE),
    "CKV2_AWS_4": ("API Gateway stage logging level", "stage logging needs an account-level CloudWatch role and ingests logs (cost); Lambda logs with 7-day retention record requests", COST),
    "CKV2_AWS_42": ("CloudFront custom SSL certificate", "a custom certificate needs ACM and a custom domain, both excluded by the project rules; the default CloudFront certificate is used", RULE),
    "CKV2_AWS_47": ("CloudFront WAF Log4j rule", "WAF is a paid service excluded by the project rules (and there is no Java in this system)", RULE),
    "CKV2_AWS_51": ("API Gateway client certificate", "client certificates authenticate the API to an HTTP backend; the backend here is a Lambda proxy integration", DESIGN),
    "CKV2_AWS_53": ("API Gateway request validation", "requests are validated in the Lambda (AccessGuard, ThresholdPolicy, limit and hours checks) with unit tests; API Gateway models would duplicate that. Planned", DESIGN),
    "CKV2_AWS_61": ("S3 lifecycle configuration", "dashboard bucket has no versioning (objects are rebuilt from git by Terraform) so there are no old versions to expire", COST),
    "CKV2_AWS_62": ("S3 event notifications", "nothing consumes bucket events; a consumer would add SNS, SQS or Lambda resources (cost and scope)", COST),
    "CKV_AWS_111": ("IAM write access without constraints", "write access is scoped to hydroguard-* names; the few wildcard resources are where AWS cannot name the resource in advance, each justified in docs/CI_PERMISSIONS.md", DESIGN),
    "CKV_AWS_115": ("Lambda reserved concurrency", "new accounts keep a minimum unreserved concurrency so a reservation can be rejected; load is bounded by API throttling and a 5-minute schedule", DESIGN),
    "CKV_AWS_116": ("Lambda dead-letter queue", "queues are not in the design and were not approved; failures are logged and stale stream records are dropped on purpose (D-12)", DESIGN),
    "CKV_AWS_117": ("Lambda inside a VPC", "Lambda runs outside a VPC by rule (no VPC or NAT gateway, cost); it only calls AWS APIs over HTTPS", RULE),
    "CKV_AWS_119": ("DynamoDB encrypted with a customer-managed KMS key", "tables use the AWS-owned key; customer-managed KMS keys are excluded by the project rules (cost)", RULE),
    "CKV_AWS_120": ("API Gateway caching", "an API cache cluster is billed hourly (cost) and responses are Cache-Control no-store by design", COST),
    "CKV_AWS_144": ("S3 cross-region replication", "replication adds a second bucket and storage (cost); single-Region project, the dashboard is rebuilt from git and the state bucket is versioned", COST),
    "CKV_AWS_145": ("S3 encrypted with KMS", "buckets use SSE-S3 (AWS-owned keys); customer-managed KMS keys are excluded by the project rules (cost)", RULE),
    "CKV_AWS_158": ("CloudWatch log group encrypted with KMS", "customer-managed KMS keys are excluded by the project rules; CloudWatch encrypts log data at rest by default", RULE),
    "CKV_AWS_173": ("Lambda environment variables encrypted with a CMK", "environment variables use the default AWS-managed encryption; customer-managed keys are excluded by the project rules and no secret is stored there", RULE),
    "CKV_AWS_174": ("CloudFront minimum TLS 1.2 on the viewer certificate", "the default cloudfront.net certificate does not let you choose the TLS floor; a custom certificate needs ACM and a custom domain, excluded by the project rules. Open item in docs/SECURITY_REVIEW.md", RULE),
    "CKV_AWS_18": ("S3 access logging", "access-log buckets add storage and requests (cost); planned for production", COST),
    "CKV_AWS_21": ("S3 versioning (dashboard bucket)", "dashboard objects are Terraform-managed from git; versions would only add storage (the state bucket is versioned)", COST),
    "CKV_AWS_225": ("API Gateway method-setting caching", "an API cache cluster is billed hourly (cost); responses are Cache-Control no-store by design", COST),
    "CKV_AWS_259": ("CloudFront HSTS with preload", "HSTS is enforced for one year with includeSubdomains; the preload directive only makes sense for an owned apex domain, not a cloudfront.net name", DESIGN),
    "CKV_AWS_26": ("SNS topic encryption", "SNS encryption needs a KMS key and customer-managed keys are excluded by the project rules; the topic carries only billing-alarm text", RULE),
    "CKV_AWS_272": ("Lambda code signing", "code signing needs AWS Signer profiles (an extra service); code is deployed only from main through the gated pipeline. Planned", DESIGN),
    "CKV_AWS_28": ("DynamoDB point-in-time recovery", "PITR is billed per GB-month; readings are simulated and re-creatable and the other tables are tiny. Documented trade-off", COST),
    "CKV_AWS_310": ("CloudFront origin failover", "a single S3 origin; failover needs a second bucket and Region (cost)", COST),
    "CKV_AWS_338": ("Log retention of at least one year", "7-day retention keeps CloudWatch Logs inside the free allowance", COST),
    "CKV_AWS_356": ("IAM policy resource wildcard", "wildcard resources exist only where AWS cannot name the resource in advance (generated IDs, list calls); each is a Wild* statement justified in docs/CI_PERMISSIONS.md and tested", DESIGN),
    "CKV_AWS_374": ("CloudFront geo restriction", "staff may sign in from anywhere; access is controlled by Cognito, not by country", DESIGN),
    "CKV_AWS_50": ("Lambda X-Ray tracing", "X-Ray is excluded by the project rules (cost)", RULE),
    "CKV_AWS_68": ("CloudFront WAF", "WAF is a paid service excluded by the project rules", RULE),
    "CKV_AWS_73": ("API Gateway X-Ray tracing", "X-Ray is excluded by the project rules (cost)", RULE),
    "CKV_AWS_76": ("API Gateway access logging", "access logging needs an account-level CloudWatch role and ingests logs (cost); planned", COST),
    "CKV_AWS_86": ("CloudFront access logging", "a log bucket adds storage and requests (cost); planned for production", COST),
}
