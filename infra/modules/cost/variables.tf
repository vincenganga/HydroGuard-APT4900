variable "project" { type = string }
variable "budget_limit_usd" { type = string }
variable "billing_alarm_threshold_usd" { type = number }
variable "notification_email" {
  type      = string
  sensitive = true
}
