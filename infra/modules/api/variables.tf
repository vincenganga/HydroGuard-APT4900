variable "project" { type = string }
variable "region" { type = string }
variable "location_id" { type = string }
variable "package_path" { type = string }
variable "package_hash" { type = string }
variable "readings_name" { type = string }
variable "readings_arn" { type = string }
variable "alerts_name" { type = string }
variable "alerts_arn" { type = string }
variable "thresholds_name" { type = string }
variable "thresholds_arn" { type = string }
variable "min_threshold_m" { type = string }
variable "max_threshold_m" { type = string }
variable "cors_origin" {
  description = "The CloudFront origin (https://xxxx.cloudfront.net), the ONLY origin allowed by CORS."
  type        = string
}
variable "user_pool_arn" { type = string }
variable "stage_name" {
  type    = string
  default = "v1"
}
variable "throttle_rate" { type = number }
variable "throttle_burst" { type = number }
variable "put_throttle_rate" { type = number }
variable "put_throttle_burst" { type = number }
variable "stale_after_minutes" {
  description = "A latest reading older than this is reported as stale, never as Normal."
  type        = number
}
