variable "region" {
  type    = string
  default = "af-south-1"
}

variable "project" {
  type    = string
  default = "hydroguard"
}

variable "location_id" {
  description = "Partition key value for the single simulated monitoring point."
  type        = string
  default     = "MP-01"
}

variable "location_name" {
  description = "Name shown in alert emails."
  type        = string
  default     = "Simulated monitoring point 1"
}

variable "initial_threshold_m" {
  description = "Seed danger threshold in metres (text, so 4.00 stays 4.00)."
  type        = string
  default     = "4.00"
}

variable "sender_address" {
  description = "Verified SES From address. Supplied from the git-ignored secrets.auto.tfvars (or a CI secret)."
  type        = string
  sensitive   = true
}

variable "notification_email" {
  description = "Receives AWS Budgets and billing-alarm emails. Git-ignored tfvars / CI secret."
  type        = string
  sensitive   = true
}

variable "test_mode" {
  description = "Adds a TEST label to alert subject and body."
  type        = bool
  default     = true
}

variable "schedule_enabled" {
  description = "Turn the 5-minute EventBridge rule on. Default off so nothing runs unless you start a test."
  type        = bool
  default     = false
}

variable "sim_seed" {
  type    = string
  default = "hydroguard"
}

variable "budget_limit_usd" {
  description = "Monthly cost budget. Strict by default (one cent)."
  type        = string
  default     = "0.01"
}

variable "billing_alarm_threshold_usd" {
  description = "CloudWatch estimated-charges alarm threshold."
  type        = number
  default     = 1
}

variable "cloudfront_price_class" {
  description = "PriceClass_200 includes the South Africa and Kenya edge locations (see modules/dashboard)."
  type        = string
  default     = "PriceClass_200"
  validation {
    condition     = contains(["PriceClass_100", "PriceClass_200", "PriceClass_All"], var.cloudfront_price_class)
    error_message = "Use PriceClass_100, PriceClass_200 or PriceClass_All."
  }
}

variable "min_threshold_m" {
  description = "Lowest danger threshold the dashboard may set (metres, text). Guards against typos."
  type        = string
  default     = "0.50"
}

variable "max_threshold_m" {
  description = "Highest danger threshold the dashboard may set (metres, text). 400 would silently switch alerts off."
  type        = string
  default     = "10.00"
}

variable "api_throttle_rate" {
  description = "Steady requests per second for the whole API stage."
  type        = number
  default     = 5
}

variable "api_throttle_burst" {
  description = "Burst requests for the whole API stage."
  type        = number
  default     = 10
}

variable "api_put_throttle_rate" {
  description = "Steady requests per second for PUT /threshold."
  type        = number
  default     = 1
}

variable "api_put_throttle_burst" {
  description = "Burst requests for PUT /threshold."
  type        = number
  default     = 2
}

variable "enable_test_auth_flow" {
  description = "Enable ALLOW_ADMIN_USER_PASSWORD_AUTH on the app client so integration tests can sign in test users with AWS admin credentials. Not a public sign-in path. Set false to harden after testing."
  type        = bool
  default     = true
}

variable "stale_after_minutes" {
  description = "Minutes after which the dashboard reports the latest reading as stale instead of Normal (passive health indicator; an active missing-reading alarm is design-only)."
  type        = number
  default     = 15
  validation {
    condition     = var.stale_after_minutes >= 1 && var.stale_after_minutes <= 1440 && floor(var.stale_after_minutes) == var.stale_after_minutes
    error_message = "Use a whole number of minutes between 1 and 1440."
  }
}

variable "schedule_until" {
  description = "Optional hard stop for scheduled readings (UTC, e.g. 2026-12-20T10:00:00Z). Scheduled invocations at or after this time store nothing, even if the rule is still enabled. Used by the R-01 script as a safety net; empty means no limit."
  type        = string
  default     = ""
  validation {
    condition     = can(regex("^$|^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$", var.schedule_until))
    error_message = "Use an empty string or a UTC time like 2026-12-20T10:00:00Z."
  }
}
