variable "project" { type = string }
variable "region" { type = string }
variable "callback_url" {
  description = "The dashboard URL (with trailing slash): the only place Cognito may redirect to."
  type        = string
}
variable "enable_admin_password_auth" {
  description = "Allow ALLOW_ADMIN_USER_PASSWORD_AUTH so the integration tests can sign in test users with admin (IAM) credentials. Not a public path. Set false to harden after testing."
  type        = bool
}
