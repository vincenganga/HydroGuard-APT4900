# GitHub Actions -> AWS with OIDC only (NFR-14): no access keys anywhere.
#
#   gha-hydroguard-plan  : READ-ONLY. Pull requests and main. Reads <project>-* resources and the state
#                          object; cannot create, change or delete anything and cannot read any data
#                          item (no Query/Scan/GetItem on the tables, except the one threshold seed row).
#   gha-hydroguard-apply : creates/changes/deletes <project>-* resources only. Assumed only by the
#                          manual deploy workflow, pinned to ONE exact subject (no wildcard).
#
# Neither role is AdministratorAccess. The role NAMES do not start with "<project>-" on purpose, so the
# apply role's own IAM permissions (limited to role/<project>-*) cannot reach itself or the plan role.
# Every permission is listed with its reason in docs/CI_PERMISSIONS.md. Statements that need a
# wildcard resource carry a sid starting "Wild" and are justified in the same file.

data "aws_caller_identity" "current" {}

locals {
  acct = data.aws_caller_identity.current.account_id
  repo = var.github_repo
  p    = var.project

  plan_subjects = ["repo:${local.repo}:pull_request", "repo:${local.repo}:ref:refs/heads/main"]
  apply_subject = var.apply_mode == "environment" ? "repo:${local.repo}:environment:${var.apply_environment}" : "repo:${local.repo}:ref:refs/heads/main"

  # --- ARN families (everything is scoped to <project>-*) ---
  iam_roles   = "arn:aws:iam::${local.acct}:role/${local.p}-*"
  lambda_fns  = "arn:aws:lambda:${var.region}:${local.acct}:function:${local.p}-*"
  log_groups  = "arn:aws:logs:${var.region}:${local.acct}:log-group:/aws/lambda/${local.p}-*"
  event_rules = "arn:aws:events:${var.region}:${local.acct}:rule/${local.p}-*"
  ddb_tables  = "arn:aws:dynamodb:${var.region}:${local.acct}:table/${local.p}-*"
  ddb_thresh  = "arn:aws:dynamodb:${var.region}:${local.acct}:table/${local.p}-thresholds"
  site_bucket = "arn:aws:s3:::${local.p}-dashboard-*"
  site_object = "arn:aws:s3:::${local.p}-dashboard-*/*"
  state_arn   = "arn:aws:s3:::${var.state_bucket}"
  state_obj   = "arn:aws:s3:::${var.state_bucket}/${var.state_key}"
  state_lock  = "arn:aws:s3:::${var.state_bucket}/${var.state_key}.tflock"
  ses_ids     = "arn:aws:ses:${var.region}:${local.acct}:identity/*"
  sns_topics  = "arn:aws:sns:us-east-1:${local.acct}:${local.p}-*"
  cw_alarms   = "arn:aws:cloudwatch:us-east-1:${local.acct}:alarm:${local.p}-*"
  budgets     = "arn:aws:budgets::${local.acct}:budget/${local.p}-*"
  apigw_apis  = "arn:aws:apigateway:${var.region}::/restapis"
  apigw_all   = "arn:aws:apigateway:${var.region}::/restapis/*"
  apigw_tags  = "arn:aws:apigateway:${var.region}::/tags/*"
  user_pools  = "arn:aws:cognito-idp:${var.region}:${local.acct}:userpool/*"
  cf_dists    = "arn:aws:cloudfront::${local.acct}:distribution/*"
  cf_oacs     = "arn:aws:cloudfront::${local.acct}:origin-access-control/*"
  cf_rhps     = "arn:aws:cloudfront::${local.acct}:response-headers-policy/*"
  cf_cache    = "arn:aws:cloudfront::${local.acct}:cache-policy/*"
}

# ------------------------------------------------------------------------------------ OIDC provider
resource "aws_iam_openid_connect_provider" "github" {
  count          = var.create_oidc_provider ? 1 : 0
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
  # No thumbprint_list: AWS validates GitHub's certificate chain itself. (If `terraform validate`
  # says the argument is required in your provider version, tell me and I will add it.)
}

data "aws_iam_openid_connect_provider" "github" {
  count = var.create_oidc_provider ? 0 : 1
  url   = "https://token.actions.githubusercontent.com"
}

locals {
  oidc_arn = var.create_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : data.aws_iam_openid_connect_provider.github[0].arn
}

# ------------------------------------------------------------------------------------ trust policies
# Exact subjects only (no wildcard) plus the audience. For a pull_request run GitHub's subject is
# "repo:<owner>/<repo>:pull_request" (it cannot include a branch). Fork pull requests get no token.
data "aws_iam_policy_document" "trust_plan" {
  statement {
    sid     = "GitHubOidcPlan"
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.oidc_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = local.plan_subjects
    }
  }
}

data "aws_iam_policy_document" "trust_apply" {
  statement {
    sid     = "GitHubOidcApply"
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.oidc_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = [local.apply_subject]
    }
  }
}

resource "aws_iam_role" "plan" {
  name                 = "gha-${local.p}-plan"
  description          = "GitHub Actions: terraform plan (read-only)"
  assume_role_policy   = data.aws_iam_policy_document.trust_plan.json
  max_session_duration = 3600
}

resource "aws_iam_role" "apply" {
  name                 = "gha-${local.p}-apply"
  description          = "GitHub Actions: terraform apply (manual, approved deploys only)"
  assume_role_policy   = data.aws_iam_policy_document.trust_apply.json
  max_session_duration = 3600
}
