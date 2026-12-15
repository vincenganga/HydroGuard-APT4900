variable "region" {
  type    = string
  default = "af-south-1"
}

variable "project" {
  description = "Prefix of every application resource. The apply role may touch only <project>-* resources."
  type        = string
  default     = "hydroguard"
}

variable "github_repo" {
  description = "owner/name of the ONLY repository whose workflows may assume the roles."
  type        = string
  default     = "vincenganga/HydroGuard"
  validation {
    condition     = can(regex("^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$", var.github_repo))
    error_message = "Use owner/name with no wildcards."
  }
}

variable "apply_mode" {
  description = <<-EOT
    How the APPLY role is pinned:
      "environment" - the job must run in the GitHub environment named below (use this when the
                      environment has required reviewers: GitHub plan permitting).
      "main_ref"    - the job must run on refs/heads/main (fallback when environments with required
                      reviewers are not available on your GitHub plan; the deploy workflow is still
                      manual-dispatch only).
  EOT
  type        = string
  default     = "environment"
  validation {
    condition     = contains(["environment", "main_ref"], var.apply_mode)
    error_message = "Use environment or main_ref."
  }
}

variable "apply_environment" {
  type    = string
  default = "production"
  validation {
    condition     = can(regex("^[A-Za-z0-9._-]+$", var.apply_environment))
    error_message = "No wildcards or spaces in the environment name."
  }
}

variable "state_bucket" {
  description = "The Terraform state bucket created by bootstrap/. Git-ignored tfvars; not a secret but kept out of the repo."
  type        = string
}

variable "state_key" {
  description = "The application's state object. The roles can reach exactly this key and its lock file."
  type        = string
  default     = "hydroguard/terraform.tfstate"
}

variable "create_oidc_provider" {
  description = "An account can have only ONE GitHub OIDC provider. Set false if `aws iam list-open-id-connect-providers` already shows token.actions.githubusercontent.com."
  type        = bool
  default     = true
}
