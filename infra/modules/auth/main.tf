# Cognito for STAFF only (FR-12, FR-13). Residents are subscriber rows with no accounts.
#
# * No self-registration: an administrator creates users (scripts/create_staff_user.sh).
# * Groups: responders (view + change threshold), viewers (view only).
# * Sign-in: the hosted UI with authorization code + PKCE on a Cognito-prefix domain (no custom
#   domain, no ACM). The app client has no secret (a static page cannot keep one).
# * Pool tier ESSENTIALS (the default for new pools): 10,000 MAU free. Not Plus, no advanced
#   security features, MFA off (SMS MFA would be a paid service).
# * Scope "openid" only, so the ID token carries sub + cognito:groups and no email address.

data "aws_caller_identity" "current" {}

locals {
  domain_prefix = "${var.project}-${substr(sha256(data.aws_caller_identity.current.account_id), 0, 8)}"
}

resource "aws_cognito_user_pool" "staff" {
  name                = "${var.project}-staff"
  deletion_protection = "INACTIVE" # so terraform destroy works at teardown
  user_pool_tier      = "ESSENTIALS"

  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]
  mfa_configuration        = "OFF"

  username_configuration {
    case_sensitive = false
  }

  password_policy {
    minimum_length                   = 12
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = true
    temporary_password_validity_days = 7
  }

  admin_create_user_config {
    allow_admin_create_user_only = true # no self-registration
  }

  # Recovery by an administrator only: no email or SMS service is involved.
  account_recovery_setting {
    recovery_mechanism {
      name     = "admin_only"
      priority = 1
    }
  }
}

resource "aws_cognito_user_group" "responders" {
  name         = "responders"
  user_pool_id = aws_cognito_user_pool.staff.id
  description  = "View readings and alerts, and change the danger threshold"
  precedence   = 1
}

resource "aws_cognito_user_group" "viewers" {
  name         = "viewers"
  user_pool_id = aws_cognito_user_pool.staff.id
  description  = "View readings and alerts only"
  precedence   = 2
}

resource "aws_cognito_user_pool_client" "dashboard" {
  name            = "${var.project}-dashboard"
  user_pool_id    = aws_cognito_user_pool.staff.id
  generate_secret = false

  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid"]
  supported_identity_providers         = ["COGNITO"]
  callback_urls                        = [var.callback_url]
  logout_urls                          = [var.callback_url]

  explicit_auth_flows = concat(
    ["ALLOW_REFRESH_TOKEN_AUTH"],
    var.enable_admin_password_auth ? ["ALLOW_ADMIN_USER_PASSWORD_AUTH"] : []
  )

  prevent_user_existence_errors = "ENABLED"
  enable_token_revocation       = true

  id_token_validity      = 60
  access_token_validity  = 60
  refresh_token_validity = 12
  token_validity_units {
    id_token      = "minutes"
    access_token  = "minutes"
    refresh_token = "hours"
  }
}

# Classic hosted UI (managed_login_version 1), available on every tier. Prefix domain
# format: <prefix>.auth.<region>.amazoncognito.com
resource "aws_cognito_user_pool_domain" "this" {
  domain                = local.domain_prefix
  user_pool_id          = aws_cognito_user_pool.staff.id
  managed_login_version = 1
}
