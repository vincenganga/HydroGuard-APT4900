# CI permissions (GitHub Actions to AWS)

Created by `ci/` (Terraform that **you** run by hand; CI never runs it). OIDC only: **no access keys exist anywhere**.
Neither role is `AdministratorAccess`, no AWS-managed policy is attached, no action is a wildcard.

| Role | Used by | Trusted subject (exact, no wildcard) | Can do |
|---|---|---|---|
| `gha-hydroguard-plan` | pull requests and pushes to `main` (`ci.yml`), and the plan step of `deploy.yml` | `repo:vincenganga/HydroGuard:pull_request` and `repo:vincenganga/HydroGuard:ref:refs/heads/main` | read `hydroguard-*` resources and the state object. Nothing else |
| `gha-hydroguard-apply` | the `apply` job of `deploy.yml` only | `repo:vincenganga/HydroGuard:environment:production` (or, in the fallback mode, `...:ref:refs/heads/main`) | create, change and delete `hydroguard-*` resources |

Both trust policies also require `aud = sts.amazonaws.com` and use `StringEquals`. Sessions last 1 hour. The role names start with
`gha-` (not `hydroguard-`) so the apply role's own IAM permissions, which only cover `role/hydroguard-*`, can never touch the CI roles.
The CI stack has its own state key (`hydroguard/ci.tfstate`) that neither role can read.

## Per service: the actions and why

Plan (read-only: every action is Get/Describe/List/View) and apply (adds the write actions). All resources are `hydroguard-*` unless
listed under "Wildcards" below.

| Service | Resources managed by Terraform | Plan role | Apply role adds |
|---|---|---|---|
| S3 (state) | the state object `hydroguard/terraform.tfstate` and its native lock file `.tflock` | `GetObject` on the state, `ListBucket`. Plans run with `-lock=false`, so the plan role never writes | `PutObject`, `DeleteObject` on exactly the state and lock keys |
| IAM | 3 Lambda roles + inline policies | `GetRole`, `GetRolePolicy`, `ListRolePolicies`, `ListAttachedRolePolicies`, `ListRoleTags`, `ListInstanceProfilesForRole` | `CreateRole`, `DeleteRole`, `UpdateAssumeRolePolicy`, `TagRole`, `UntagRole`, `PutRolePolicy`, `DeleteRolePolicy`; `PassRole` **to Lambda only** (condition). No `Attach/DetachRolePolicy`, no `CreatePolicy`, no users, no keys |
| Lambda | 3 functions, permissions, invoke config | `GetFunction*`, `GetPolicy`, `ListVersionsByFunction`, `ListTags` | `Create/Delete/UpdateFunctionCode/UpdateFunctionConfiguration`, `AddPermission`, `RemovePermission`, invoke-config, tags. **No `InvokeFunction`** |
| Lambda mappings | the DynamoDB-stream trigger | `GetEventSourceMapping`, `ListEventSourceMappings` | `Create/Update/DeleteEventSourceMapping` |
| CloudWatch Logs | 3 log groups (7-day retention) | tag reads, `DescribeLogGroups` | `CreateLogGroup`, `DeleteLogGroup`, `PutRetentionPolicy`, `DeleteRetentionPolicy`, tags |
| EventBridge | the 5-minute rule and its target | `DescribeRule`, `ListTargetsByRule`, `ListTagsForResource` | `PutRule`, `DeleteRule`, `Enable/DisableRule`, `PutTargets`, `RemoveTargets`, tags |
| DynamoDB | 4 tables (+ the seeded threshold row) | `Describe*`, `ListTagsOfResource`; `GetItem` on the **thresholds** table only | table create/update/delete/tag; `GetItem/PutItem/UpdateItem/DeleteItem` on the **thresholds** table only. Never `Query`/`Scan`/items of readings, alerts or **subscribers** |
| S3 (dashboard) | the private bucket, its policy, public-access block, SSE-S3, ownership, 4 objects | bucket `Get*`, `ListBucket`, `GetObject` | bucket create/delete/policy/encryption/ownership/public-access-block/tagging; object put/delete (+versions for `force_destroy`) |
| SES | the sender identity | `GetIdentityVerificationAttributes` | `VerifyEmailIdentity`, `DeleteIdentity`. **No `SendEmail`** |
| SNS (us-east-1) | the billing topic + email subscription | `GetTopicAttributes`, `ListTagsForResource`, subscription reads | create/delete topic, `Subscribe`, `Unsubscribe`, attributes, tags. **No `Publish`** |
| CloudWatch (us-east-1) | the billing alarm | `DescribeAlarms`, `ListTagsForResource` | `PutMetricAlarm`, `DeleteAlarms`, tags |
| Budgets | the strict budget | `ViewBudget`, `ListTagsForResource` | `ModifyBudget`, tags |
| API Gateway | REST API, authoriser, methods, stage, throttling | `GET` | `GET/POST/PUT/PATCH/DELETE` on this Region's `restapis` |
| Cognito | user pool, 2 groups, client, hosted-UI domain | `Describe*`, `Get*`, `List*` | pool, client, group, domain create/update/delete, MFA config, tags. **No `Admin*` user actions** |
| CloudFront | distribution, OAC, response-headers policy | `Get*`, `ListTagsForResource`, `ListCachePolicies` | create/update/delete of those three kinds |

## Wildcards (every statement id starting `Wild`)

AWS cannot name these in advance (IDs are generated when the resource is created) or the call is a list/describe. Each is limited to
the account and Region, and the reason is stated; the unit tests fail if a wildcard statement is not named `Wild*` and listed here.

| Statement id (role) | Resource | Why a wildcard is unavoidable | What it exposes |
|---|---|---|---|
| `WildLambdaMappingsRead` (plan) | `*` | mapping IDs are generated UUIDs | read mapping settings in the account |
| `WildLambdaMappingsCreateUpdate` (apply) | `*` + condition `lambda:FunctionArn` = `function:hydroguard-*` | the mapping does not exist yet | none beyond this project's functions (condition) |
| `WildLambdaMappingsGetDelete` (apply) | `*` | UUIDs cannot be limited by function name | could delete another mapping in the account (there are none) |
| `WildLogsDescribe` (both) | `log-group:*` | a list call cannot be scoped to one name | list log-group names in the Region |
| `WildSesIdentityRead` / `WildSesIdentityManage` | `identity/*` in this account and Region | the sender is an arbitrary email address, not `hydroguard-` prefixed | could verify or **delete other SES identities**, including the subscribers' (apply). No `SendEmail` |
| `WildCloudWatchDescribeAlarms` (both) | `*` | `DescribeAlarms` has no resource-level support | list alarms |
| `WildApiGatewayRead` / `WildApiGatewayManage` | `/restapis`, `/restapis/*`, `/tags/*` in this Region | REST API IDs are generated | could change any REST API in the Region (there is only ours) |
| `WildCognitoRead` / `WildCognitoManage` | `userpool/*` in this account and Region | pool IDs are generated | could change any user pool in the Region |
| `WildCognitoCreatePool` (apply) | `*` | the pool does not exist yet | create a pool |
| `WildCognitoDomainDescribe` (both) | `*` | looked up by domain name | read a domain's settings |
| `WildCloudFrontRead` / `WildCloudFrontManage` | `distribution/*`, `origin-access-control/*`, `response-headers-policy/*`, `cache-policy/*` | IDs are generated | could change any distribution in the account |
| `WildCloudFrontCreate` (apply) / `WildCloudFrontList` (plan) | `*` | create and list calls cannot name what does not exist yet | create CloudFront resources |

## What neither role can do (tested)

Read subscribers (or any item of readings and alerts); send email; invoke a Lambda; create IAM users, access keys, policies or
OIDC providers; attach managed policies; change the CI roles or the CI state; use KMS, EC2/VPC/NAT, Secrets Manager, Glue, load
balancers, WAF, Route 53, ACM, SMS, X-Ray, Cost Explorer, IAM Identity Center or Organizations; touch any resource not named
`hydroguard-*`; act in a Region other than `af-south-1` (plus `us-east-1` for the billing alarm and SNS topic).

## Residual risks (stated plainly)

1. **The apply role can grant `hydroguard-*` roles any permission** (`PutRolePolicy`) and can create the triggers (rule, stream mapping, API) that
   run those functions, so a compromised apply job could in principle reach beyond this list. It has no `InvokeFunction` and no policy
   attachment, and it is reachable only from the manual deploy workflow behind the pinned subject (and the environment's reviewers, when your
   GitHub plan has them). A **permissions boundary** that caps what those roles can ever be granted is the proper fix. **Planned, not built**: it
   would change the three existing Lambda roles, and I cannot test that without risking your running system.
2. **These action lists come from my knowledge of what Terraform's AWS provider calls. I could not verify them against the provider's source.**
   An action I missed shows up as an `AccessDenied` in the first real run; add it under the same statement in `ci/policies.tf`, re-apply
   `ci/` by hand, re-run. `scripts/verify_ci_policies.py` (the AWS policy simulator, free) checks the roles against the same lists before
   the first run.
3. GitHub subject format: GitHub's reference page shows name-based subjects (used here). A third-party tool's documentation mentions
   GitHub "immutable subject claims" in 2026 that add numeric IDs; I could not confirm that against GitHub's own pages. If the OIDC step
   fails with "Not authorized to perform sts:AssumeRoleWithWebIdentity", the workflow prints the token's `sub` claim (not a secret); send it to me.
