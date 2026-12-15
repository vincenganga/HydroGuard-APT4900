# Permissions for the two CI roles. See docs/CI_PERMISSIONS.md for the reason behind every service.
# Rules: no "*" actions; every resource is scoped to <project>-* unless the statement id starts with
# "Wild" (the AWS API cannot name the resource in advance: generated IDs, or a list/describe call).
# Role and policy names start with "gha-", so the apply role's IAM actions (role/<project>-* only)
# can never touch the CI roles themselves.

# ====================================================================================== PLAN (read-only)
data "aws_iam_policy_document" "plan_a" {
  #checkov:skip=CKV_AWS_356:wildcard resources exist only where AWS cannot name the resource in advance (generated IDs, list calls); each is a Wild* statement justified in docs/CI_PERMISSIONS.md and tested
  statement {
    sid       = "StateRead"
    actions   = ["s3:GetObject"]
    resources = [local.state_obj] # read the state; with -lock=false the plan role never writes
  }
  statement {
    sid       = "StateList"
    actions   = ["s3:ListBucket"]
    resources = [local.state_arn]
  }
  statement {
    sid = "DynamoDbDescribe"
    actions = [
      "dynamodb:DescribeTable", "dynamodb:DescribeContinuousBackups", "dynamodb:DescribeTimeToLive",
      "dynamodb:ListTagsOfResource", "dynamodb:DescribeContributorInsights",
      "dynamodb:DescribeKinesisStreamingDestination", "dynamodb:DescribeTableReplicaAutoScaling",
    ]
    resources = [local.ddb_tables]
  }
  statement {
    sid       = "DynamoDbThresholdSeedRow"
    actions   = ["dynamodb:GetItem"] # terraform reads the seeded threshold row; no other table can be read
    resources = [local.ddb_thresh]
  }
  statement {
    sid = "LambdaRead"
    actions = [
      "lambda:GetFunction", "lambda:GetFunctionConfiguration", "lambda:GetFunctionCodeSigningConfig",
      "lambda:GetFunctionEventInvokeConfig", "lambda:GetPolicy", "lambda:ListVersionsByFunction",
      "lambda:ListTags", "lambda:GetRuntimeManagementConfig",
    ]
    resources = [local.lambda_fns]
  }
  statement {
    sid       = "WildLambdaMappingsRead"
    actions   = ["lambda:GetEventSourceMapping", "lambda:ListEventSourceMappings"]
    resources = ["*"] # mapping IDs are generated UUIDs
  }
  statement {
    sid = "IamRolesRead"
    actions = [
      "iam:GetRole", "iam:GetRolePolicy", "iam:ListRolePolicies", "iam:ListAttachedRolePolicies",
      "iam:ListRoleTags", "iam:ListInstanceProfilesForRole",
    ]
    resources = [local.iam_roles]
  }
  statement {
    sid       = "LogsTagsRead"
    actions   = ["logs:ListTagsForResource", "logs:ListTagsLogGroup"]
    resources = [local.log_groups]
  }
  statement {
    sid       = "WildLogsDescribe"
    actions   = ["logs:DescribeLogGroups"]
    resources = ["arn:aws:logs:${var.region}:${local.acct}:log-group:*"] # a list call cannot be scoped to one name
  }
  statement {
    sid       = "EventsRead"
    actions   = ["events:DescribeRule", "events:ListTargetsByRule", "events:ListTagsForResource"]
    resources = [local.event_rules]
  }
  statement {
    sid       = "WildSesIdentityRead"
    actions   = ["ses:GetIdentityVerificationAttributes"]
    resources = [local.ses_ids] # the sender address is arbitrary text, not <project>-prefixed
  }
}

data "aws_iam_policy_document" "plan_b" {
  #checkov:skip=CKV_AWS_356:wildcard resources exist only where AWS cannot name the resource in advance (generated IDs, list calls); each is a Wild* statement justified in docs/CI_PERMISSIONS.md and tested
  statement {
    sid = "SnsRead"
    actions = [
      "sns:GetTopicAttributes", "sns:ListTagsForResource", "sns:GetSubscriptionAttributes",
      "sns:ListSubscriptionsByTopic",
    ]
    resources = [local.sns_topics]
  }
  statement {
    sid       = "CloudWatchAlarmTagsRead"
    actions   = ["cloudwatch:ListTagsForResource"]
    resources = [local.cw_alarms]
  }
  statement {
    sid       = "WildCloudWatchDescribeAlarms"
    actions   = ["cloudwatch:DescribeAlarms"]
    resources = ["*"] # DescribeAlarms does not support resource-level permissions
  }
  statement {
    sid       = "BudgetsRead"
    actions   = ["budgets:ViewBudget", "budgets:ListTagsForResource"]
    resources = [local.budgets]
  }
  statement {
    sid       = "WildApiGatewayRead"
    actions   = ["apigateway:GET"]
    resources = [local.apigw_apis, local.apigw_all, local.apigw_tags] # REST API IDs are generated
  }
  statement {
    sid = "WildCognitoRead"
    actions = [
      "cognito-idp:DescribeUserPool", "cognito-idp:DescribeUserPoolClient", "cognito-idp:GetGroup",
      "cognito-idp:GetUserPoolMfaConfig", "cognito-idp:ListUserPoolClients", "cognito-idp:ListTagsForResource",
      "cognito-idp:GetLogDeliveryConfiguration",
    ]
    resources = [local.user_pools] # user pool IDs are generated
  }
  statement {
    sid       = "WildCognitoDomainDescribe"
    actions   = ["cognito-idp:DescribeUserPoolDomain"]
    resources = ["*"] # looked up by domain name, not by pool ARN
  }
  statement {
    sid = "WildCloudFrontRead"
    actions = [
      "cloudfront:GetDistribution", "cloudfront:GetDistributionConfig", "cloudfront:ListTagsForResource",
      "cloudfront:GetOriginAccessControl", "cloudfront:GetResponseHeadersPolicy", "cloudfront:GetCachePolicy",
    ]
    resources = [local.cf_dists, local.cf_oacs, local.cf_rhps, local.cf_cache] # IDs are generated
  }
  statement {
    sid       = "WildCloudFrontList"
    actions   = ["cloudfront:ListCachePolicies"]
    resources = ["*"] # the managed cache policy is looked up by name (a list call)
  }
  statement {
    sid = "SiteBucketRead"
    actions = [
      "s3:ListBucket", "s3:GetBucketLocation", "s3:GetBucketPolicy", "s3:GetBucketPublicAccessBlock",
      "s3:GetEncryptionConfiguration", "s3:GetBucketOwnershipControls", "s3:GetBucketTagging", "s3:GetBucketAcl",
      "s3:GetBucketCORS", "s3:GetBucketWebsite", "s3:GetBucketVersioning", "s3:GetBucketLogging",
      "s3:GetBucketRequestPayment", "s3:GetAccelerateConfiguration", "s3:GetLifecycleConfiguration",
      "s3:GetReplicationConfiguration", "s3:GetBucketObjectLockConfiguration",
    ]
    resources = [local.site_bucket]
  }
  statement {
    sid       = "SiteObjectsRead"
    actions   = ["s3:GetObject", "s3:GetObjectTagging"] # the dashboard files are Terraform-managed objects
    resources = [local.site_object]
  }
}

# ====================================================================================== APPLY
data "aws_iam_policy_document" "apply_core" {
  #checkov:skip=CKV_AWS_111:write access is scoped to hydroguard-* names; the few wildcard resources are where AWS cannot name the resource in advance, each justified in docs/CI_PERMISSIONS.md
  #checkov:skip=CKV_AWS_356:wildcard resources exist only where AWS cannot name the resource in advance (generated IDs, list calls); each is a Wild* statement justified in docs/CI_PERMISSIONS.md and tested
  statement {
    sid       = "StateReadWrite"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = [local.state_obj, local.state_lock] # exactly these two keys (state + native lock file)
  }
  statement {
    sid       = "StateList"
    actions   = ["s3:ListBucket"]
    resources = [local.state_arn]
  }
  statement {
    sid = "IamRolesManage"
    actions = [
      "iam:CreateRole", "iam:DeleteRole", "iam:GetRole", "iam:UpdateAssumeRolePolicy", "iam:TagRole",
      "iam:UntagRole", "iam:ListRoleTags", "iam:PutRolePolicy", "iam:GetRolePolicy", "iam:DeleteRolePolicy",
      "iam:ListRolePolicies", "iam:ListAttachedRolePolicies", "iam:ListInstanceProfilesForRole",
    ]
    resources = [local.iam_roles] # role/<project>-* only; the CI roles are named gha-* and are out of reach
  }
  statement {
    sid       = "IamPassRoleToLambdaOnly"
    actions   = ["iam:PassRole"]
    resources = [local.iam_roles]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["lambda.amazonaws.com"]
    }
  }
  statement {
    sid = "LambdaManage"
    actions = [
      "lambda:CreateFunction", "lambda:DeleteFunction", "lambda:GetFunction", "lambda:GetFunctionConfiguration",
      "lambda:GetFunctionCodeSigningConfig", "lambda:UpdateFunctionCode", "lambda:UpdateFunctionConfiguration",
      "lambda:ListVersionsByFunction", "lambda:GetPolicy", "lambda:AddPermission", "lambda:RemovePermission",
      "lambda:PutFunctionEventInvokeConfig", "lambda:GetFunctionEventInvokeConfig",
      "lambda:UpdateFunctionEventInvokeConfig", "lambda:DeleteFunctionEventInvokeConfig",
      "lambda:TagResource", "lambda:UntagResource", "lambda:ListTags", "lambda:GetRuntimeManagementConfig",
    ]
    resources = [local.lambda_fns]
  }
  statement {
    sid       = "WildLambdaMappingsCreateUpdate"
    actions   = ["lambda:CreateEventSourceMapping", "lambda:UpdateEventSourceMapping"]
    resources = ["*"] # the mapping does not exist yet when it is created
    condition {
      test     = "ArnLike"
      variable = "lambda:FunctionArn"
      values   = [local.lambda_fns] # but only for this project's functions
    }
  }
  statement {
    sid       = "WildLambdaMappingsGetDelete"
    actions   = ["lambda:GetEventSourceMapping", "lambda:DeleteEventSourceMapping", "lambda:ListEventSourceMappings"]
    resources = ["*"] # mapping IDs are generated UUIDs; cannot be limited by function name
  }
  statement {
    sid = "LogGroupsManage"
    actions = [
      "logs:CreateLogGroup", "logs:DeleteLogGroup", "logs:PutRetentionPolicy", "logs:DeleteRetentionPolicy",
      "logs:TagResource", "logs:UntagResource", "logs:ListTagsForResource", "logs:ListTagsLogGroup",
    ]
    resources = [local.log_groups, "${local.log_groups}:*"]
  }
  statement {
    sid       = "WildLogsDescribe"
    actions   = ["logs:DescribeLogGroups"]
    resources = ["arn:aws:logs:${var.region}:${local.acct}:log-group:*"] # a list call cannot be scoped to one name
  }
  statement {
    sid = "EventsManage"
    actions = [
      "events:PutRule", "events:DeleteRule", "events:DescribeRule", "events:EnableRule", "events:DisableRule",
      "events:PutTargets", "events:RemoveTargets", "events:ListTargetsByRule", "events:ListTagsForResource",
      "events:TagResource", "events:UntagResource",
    ]
    resources = [local.event_rules]
  }
}

data "aws_iam_policy_document" "apply_data" {
  #checkov:skip=CKV_AWS_356:wildcard resources exist only where AWS cannot name the resource in advance (generated IDs, list calls); each is a Wild* statement justified in docs/CI_PERMISSIONS.md and tested
  statement {
    sid = "DynamoDbTablesManage"
    actions = [
      "dynamodb:CreateTable", "dynamodb:DeleteTable", "dynamodb:DescribeTable", "dynamodb:UpdateTable",
      "dynamodb:DescribeContinuousBackups", "dynamodb:UpdateContinuousBackups", "dynamodb:DescribeTimeToLive",
      "dynamodb:UpdateTimeToLive", "dynamodb:ListTagsOfResource", "dynamodb:TagResource", "dynamodb:UntagResource",
      "dynamodb:DescribeContributorInsights", "dynamodb:DescribeKinesisStreamingDestination",
      "dynamodb:DescribeTableReplicaAutoScaling",
    ]
    resources = [local.ddb_tables]
  }
  statement {
    sid       = "DynamoDbThresholdSeedRow"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"]
    resources = [local.ddb_thresh] # only the seeded row's table; never readings, alerts or subscribers
  }
  statement {
    sid = "SiteBucketManage"
    actions = [
      "s3:CreateBucket", "s3:DeleteBucket", "s3:ListBucket", "s3:ListBucketVersions", "s3:GetBucketLocation",
      "s3:GetBucketPolicy", "s3:PutBucketPolicy", "s3:DeleteBucketPolicy", "s3:GetBucketPublicAccessBlock",
      "s3:PutBucketPublicAccessBlock", "s3:GetEncryptionConfiguration", "s3:PutEncryptionConfiguration",
      "s3:GetBucketOwnershipControls", "s3:PutBucketOwnershipControls", "s3:DeleteBucketOwnershipControls",
      "s3:GetBucketTagging", "s3:PutBucketTagging", "s3:GetBucketAcl", "s3:GetBucketCORS", "s3:GetBucketWebsite",
      "s3:GetBucketVersioning", "s3:GetBucketLogging", "s3:GetBucketRequestPayment", "s3:GetAccelerateConfiguration",
      "s3:GetLifecycleConfiguration", "s3:GetReplicationConfiguration", "s3:GetBucketObjectLockConfiguration",
    ]
    resources = [local.site_bucket]
  }
  statement {
    sid = "SiteObjectsManage"
    actions = [
      "s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:GetObjectVersion", "s3:DeleteObjectVersion",
      "s3:GetObjectTagging", "s3:PutObjectTagging",
    ]
    resources = [local.site_object]
  }
  statement {
    sid       = "WildSesIdentityManage"
    actions   = ["ses:VerifyEmailIdentity", "ses:DeleteIdentity", "ses:GetIdentityVerificationAttributes"]
    resources = [local.ses_ids] # the sender address is arbitrary text, so it cannot be <project>-prefixed
  }
  statement {
    sid = "SnsBillingTopicManage"
    actions = [
      "sns:CreateTopic", "sns:DeleteTopic", "sns:GetTopicAttributes", "sns:SetTopicAttributes",
      "sns:ListTagsForResource", "sns:TagResource", "sns:UntagResource", "sns:Subscribe", "sns:Unsubscribe",
      "sns:GetSubscriptionAttributes", "sns:SetSubscriptionAttributes", "sns:ListSubscriptionsByTopic",
    ]
    resources = [local.sns_topics]
  }
  statement {
    sid = "CloudWatchAlarmsManage"
    actions = [
      "cloudwatch:PutMetricAlarm", "cloudwatch:DeleteAlarms", "cloudwatch:ListTagsForResource",
      "cloudwatch:TagResource", "cloudwatch:UntagResource",
    ]
    resources = [local.cw_alarms]
  }
  statement {
    sid       = "WildCloudWatchDescribeAlarms"
    actions   = ["cloudwatch:DescribeAlarms"]
    resources = ["*"] # DescribeAlarms does not support resource-level permissions
  }
  statement {
    sid       = "BudgetsManage"
    actions   = ["budgets:ViewBudget", "budgets:ModifyBudget", "budgets:ListTagsForResource", "budgets:TagResource", "budgets:UntagResource"]
    resources = [local.budgets]
  }
}

data "aws_iam_policy_document" "apply_edge" {
  #checkov:skip=CKV_AWS_111:write access is scoped to hydroguard-* names; the few wildcard resources are where AWS cannot name the resource in advance, each justified in docs/CI_PERMISSIONS.md
  #checkov:skip=CKV_AWS_356:wildcard resources exist only where AWS cannot name the resource in advance (generated IDs, list calls); each is a Wild* statement justified in docs/CI_PERMISSIONS.md and tested
  statement {
    sid       = "WildApiGatewayManage"
    actions   = ["apigateway:GET", "apigateway:POST", "apigateway:PUT", "apigateway:PATCH", "apigateway:DELETE"]
    resources = [local.apigw_apis, local.apigw_all, local.apigw_tags] # REST API IDs are generated
  }
  statement {
    sid       = "WildCognitoCreatePool"
    actions   = ["cognito-idp:CreateUserPool"]
    resources = ["*"] # the pool does not exist yet
  }
  statement {
    sid = "WildCognitoManage"
    actions = [
      "cognito-idp:DeleteUserPool", "cognito-idp:DescribeUserPool", "cognito-idp:UpdateUserPool",
      "cognito-idp:CreateUserPoolClient", "cognito-idp:UpdateUserPoolClient", "cognito-idp:DeleteUserPoolClient",
      "cognito-idp:DescribeUserPoolClient", "cognito-idp:ListUserPoolClients", "cognito-idp:CreateGroup",
      "cognito-idp:UpdateGroup", "cognito-idp:DeleteGroup", "cognito-idp:GetGroup", "cognito-idp:CreateUserPoolDomain",
      "cognito-idp:UpdateUserPoolDomain", "cognito-idp:DeleteUserPoolDomain", "cognito-idp:SetUserPoolMfaConfig",
      "cognito-idp:GetUserPoolMfaConfig", "cognito-idp:TagResource", "cognito-idp:UntagResource",
      "cognito-idp:ListTagsForResource", "cognito-idp:GetLogDeliveryConfiguration",
    ]
    resources = [local.user_pools] # user pool IDs are generated
  }
  statement {
    sid       = "WildCognitoDomainDescribe"
    actions   = ["cognito-idp:DescribeUserPoolDomain"]
    resources = ["*"] # looked up by domain name, not by pool ARN
  }
  statement {
    sid = "WildCloudFrontCreate"
    actions = [
      "cloudfront:CreateDistribution", "cloudfront:CreateDistributionWithTags", "cloudfront:CreateOriginAccessControl",
      "cloudfront:CreateResponseHeadersPolicy", "cloudfront:ListCachePolicies",
    ]
    resources = ["*"] # create and list calls cannot name a resource that does not exist yet
  }
  statement {
    sid = "WildCloudFrontManage"
    actions = [
      "cloudfront:GetDistribution", "cloudfront:GetDistributionConfig", "cloudfront:UpdateDistribution",
      "cloudfront:DeleteDistribution", "cloudfront:TagResource", "cloudfront:UntagResource",
      "cloudfront:ListTagsForResource", "cloudfront:GetOriginAccessControl", "cloudfront:UpdateOriginAccessControl",
      "cloudfront:DeleteOriginAccessControl", "cloudfront:GetResponseHeadersPolicy",
      "cloudfront:UpdateResponseHeadersPolicy", "cloudfront:DeleteResponseHeadersPolicy", "cloudfront:GetCachePolicy",
    ]
    resources = [local.cf_dists, local.cf_oacs, local.cf_rhps, local.cf_cache] # IDs are generated
  }
}

# ---------------------------------------------------------------------------------- policies + attachments
resource "aws_iam_policy" "plan_a" {
  name   = "gha-${local.p}-plan-a"
  policy = data.aws_iam_policy_document.plan_a.json
}

resource "aws_iam_policy" "plan_b" {
  name   = "gha-${local.p}-plan-b"
  policy = data.aws_iam_policy_document.plan_b.json
}

resource "aws_iam_policy" "apply_core" {
  name   = "gha-${local.p}-apply-core"
  policy = data.aws_iam_policy_document.apply_core.json
}

resource "aws_iam_policy" "apply_data" {
  name   = "gha-${local.p}-apply-data"
  policy = data.aws_iam_policy_document.apply_data.json
}

resource "aws_iam_policy" "apply_edge" {
  name   = "gha-${local.p}-apply-edge"
  policy = data.aws_iam_policy_document.apply_edge.json
}

resource "aws_iam_role_policy_attachment" "plan" {
  for_each   = { a = aws_iam_policy.plan_a.arn, b = aws_iam_policy.plan_b.arn }
  role       = aws_iam_role.plan.name
  policy_arn = each.value
}

resource "aws_iam_role_policy_attachment" "apply" {
  for_each = {
    core = aws_iam_policy.apply_core.arn
    data = aws_iam_policy.apply_data.arn
    edge = aws_iam_policy.apply_edge.arn
  }
  role       = aws_iam_role.apply.name
  policy_arn = each.value
}
