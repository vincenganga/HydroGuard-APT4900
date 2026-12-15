variable "project" { type = string }
variable "region" { type = string }
variable "location_name" { type = string }
variable "sender_address" {
  type      = string
  sensitive = true
}
variable "test_mode" { type = bool }
variable "readings_stream" { type = string }
variable "thresholds_arn" { type = string }
variable "thresholds_name" { type = string }
variable "alerts_arn" { type = string }
variable "alerts_name" { type = string }
variable "subscribers_arn" { type = string }
variable "subscribers_name" { type = string }
variable "package_path" { type = string }
variable "package_hash" { type = string }
