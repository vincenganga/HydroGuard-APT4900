# Four DynamoDB tables (Table 4.9, with `recipients` renamed `subscribers`).
#
# COST: PROVISIONED capacity inside the Always Free allowance (25 WCU + 25 RCU
# per Region, shared by ALL tables in the account/Region). This module uses
# 7 WCU + 10 RCU. No auto scaling, no point-in-time recovery, no backups.
# NFR-12: encryption at rest uses the DynamoDB default (AWS-owned key) because
# no server_side_encryption block is set.

resource "aws_dynamodb_table" "readings" {
  #checkov:skip=CKV2_AWS_16:fixed small provisioned capacity inside the Always Free allowance; auto scaling adds CloudWatch alarms and unbounded capacity (cost)
  #checkov:skip=CKV_AWS_119:tables use the AWS-owned key; customer-managed KMS keys are excluded by the project rules (cost)
  #checkov:skip=CKV_AWS_28:PITR is billed per GB-month; readings are simulated and re-creatable and the other tables are tiny. Documented trade-off
  name           = "${var.project}-readings"
  billing_mode   = "PROVISIONED"
  read_capacity  = 3
  write_capacity = 3
  hash_key       = "location_id"
  range_key      = "timestamp" # ISO 8601 UTC text, sorts in time order

  attribute {
    name = "location_id"
    type = "S"
  }
  attribute {
    name = "timestamp"
    type = "S"
  }

  stream_enabled   = true # starts the evaluation Lambda
  stream_view_type = "NEW_IMAGE"

  point_in_time_recovery {
    enabled = false # PITR is billed per GB-month
  }
}

resource "aws_dynamodb_table" "thresholds" {
  #checkov:skip=CKV2_AWS_16:fixed small provisioned capacity inside the Always Free allowance; auto scaling adds CloudWatch alarms and unbounded capacity (cost)
  #checkov:skip=CKV_AWS_119:tables use the AWS-owned key; customer-managed KMS keys are excluded by the project rules (cost)
  #checkov:skip=CKV_AWS_28:PITR is billed per GB-month; readings are simulated and re-creatable and the other tables are tiny. Documented trade-off
  name           = "${var.project}-thresholds"
  billing_mode   = "PROVISIONED"
  read_capacity  = 2
  write_capacity = 1
  hash_key       = "location_id"

  attribute {
    name = "location_id"
    type = "S"
  }

  point_in_time_recovery {
    enabled = false
  }
}

resource "aws_dynamodb_table" "alerts" {
  #checkov:skip=CKV2_AWS_16:fixed small provisioned capacity inside the Always Free allowance; auto scaling adds CloudWatch alarms and unbounded capacity (cost)
  #checkov:skip=CKV_AWS_119:tables use the AWS-owned key; customer-managed KMS keys are excluded by the project rules (cost)
  #checkov:skip=CKV_AWS_28:PITR is billed per GB-month; readings are simulated and re-creatable and the other tables are tiny. Documented trade-off
  name           = "${var.project}-alerts"
  billing_mode   = "PROVISIONED"
  read_capacity  = 3
  write_capacity = 2
  hash_key       = "location_id"
  range_key      = "reading_timestamp"

  attribute {
    name = "location_id"
    type = "S"
  }
  attribute {
    name = "reading_timestamp"
    type = "S"
  }

  point_in_time_recovery {
    enabled = false
  }
}

# Opt-in subscribers. `contact` is an email address now, an E.164 number later.
# Attributes (not key attributes, so not declared): channel (email|sms),
# audience (resident|staff), opted_in_at (UTC), status (active|opted_out).
# Rows are written by scripts/add_subscribers.sh, never by Terraform.
resource "aws_dynamodb_table" "subscribers" {
  #checkov:skip=CKV2_AWS_16:fixed small provisioned capacity inside the Always Free allowance; auto scaling adds CloudWatch alarms and unbounded capacity (cost)
  #checkov:skip=CKV_AWS_119:tables use the AWS-owned key; customer-managed KMS keys are excluded by the project rules (cost)
  #checkov:skip=CKV_AWS_28:PITR is billed per GB-month; readings are simulated and re-creatable and the other tables are tiny. Documented trade-off
  name           = "${var.project}-subscribers"
  billing_mode   = "PROVISIONED"
  read_capacity  = 2
  write_capacity = 1
  hash_key       = "location_id"
  range_key      = "contact"

  attribute {
    name = "location_id"
    type = "S"
  }
  attribute {
    name = "contact"
    type = "S"
  }

  point_in_time_recovery {
    enabled = false
  }
}

# Seed the threshold once. ignore_changes stops Terraform undoing a later
# change made through the dashboard (FR-14).
resource "aws_dynamodb_table_item" "threshold_seed" {
  table_name = aws_dynamodb_table.thresholds.name
  hash_key   = aws_dynamodb_table.thresholds.hash_key
  item = jsonencode({
    location_id  = { S = var.location_id }
    limit_m      = { N = var.initial_threshold_m }
    last_changed = { S = replace(timestamp(), "Z", ".000000Z") }
  })

  lifecycle {
    ignore_changes = [item]
  }
}
