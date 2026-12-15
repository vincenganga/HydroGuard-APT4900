# Ingestion Lambda + the 5-minute EventBridge rule (FR-01..FR-05, NFR-10).

resource "aws_cloudwatch_log_group" "this" {
  #checkov:skip=CKV_AWS_158:customer-managed KMS keys are excluded by the project rules; CloudWatch encrypts log data at rest by default
  #checkov:skip=CKV_AWS_338:7-day retention keeps CloudWatch Logs inside the free allowance
  name              = "/aws/lambda/${var.project}-ingestion"
  retention_in_days = 7 # CloudWatch Logs bills for stored data; keep it short
}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

# NFR-10: only what this function calls - write to its own log group and PutItem on readings.
data "aws_iam_policy_document" "permissions" {
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.this.arn}:*"]
  }
  statement {
    sid       = "PutReadings"
    actions   = ["dynamodb:PutItem"]
    resources = [var.readings_arn]
  }
}

resource "aws_iam_role" "this" {
  name               = "${var.project}-ingestion"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

resource "aws_iam_role_policy" "this" {
  name   = "least-privilege"
  role   = aws_iam_role.this.id
  policy = data.aws_iam_policy_document.permissions.json
}

resource "aws_lambda_function" "this" {
  #checkov:skip=CKV_AWS_115:new accounts keep a minimum unreserved concurrency so a reservation can be rejected; load is bounded by API throttling and a 5-minute schedule
  #checkov:skip=CKV_AWS_116:queues are not in the design and were not approved; failures are logged and stale stream records are dropped on purpose (D-12)
  #checkov:skip=CKV_AWS_117:Lambda runs outside a VPC by rule (no VPC or NAT gateway, cost); it only calls AWS APIs over HTTPS
  #checkov:skip=CKV_AWS_173:environment variables use the default AWS-managed encryption; customer-managed keys are excluded by the project rules and no secret is stored there
  #checkov:skip=CKV_AWS_272:code signing needs AWS Signer profiles (an extra service); code is deployed only from main through the gated pipeline. Planned
  #checkov:skip=CKV_AWS_50:X-Ray is excluded by the project rules (cost)
  function_name    = "${var.project}-ingestion"
  role             = aws_iam_role.this.arn
  runtime          = "python3.13"
  handler          = "ingestion.handler.lambda_handler"
  filename         = var.package_path
  source_code_hash = var.package_hash
  timeout          = 10
  memory_size      = 128 # runs outside a VPC

  environment {
    variables = {
      READINGS_TABLE = var.readings_name
      LOCATION_ID    = var.location_id
      SIM_SEED       = var.sim_seed
      SCHEDULE_UNTIL = var.schedule_until == "" ? "none" : var.schedule_until # "none" = no limit; a hard stop for scheduled readings (R-01 safety net)
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.this.name
  }

  depends_on = [aws_iam_role_policy.this]
}

# A failed scheduled run must not be retried later: a late retry would store an
# old reading as a fresh stream record and could trigger a late alert.
resource "aws_lambda_function_event_invoke_config" "this" {
  function_name                = aws_lambda_function.this.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

# Cron-aligned: every 5 minutes on the clock (minutes 0, 5, 10 ...). The Lambda
# derives the simulation cycle from the scheduled time. Operational addition:
# the rule is DISABLED unless var.schedule_enabled is true.
resource "aws_cloudwatch_event_rule" "schedule" {
  name                = "${var.project}-every-5-minutes"
  description         = "Invokes the ingestion function every 5 minutes (FR-01)"
  schedule_expression = "cron(0/5 * * * ? *)"
  state               = var.schedule_enabled ? "ENABLED" : "DISABLED"
}

resource "aws_cloudwatch_event_target" "ingestion" {
  rule = aws_cloudwatch_event_rule.schedule.name
  arn  = aws_lambda_function.this.arn
  # No `input`: the target gets the standard scheduled event, which can never carry an inject value.
}

resource "aws_lambda_permission" "events" {
  statement_id  = "AllowEventBridgeRule"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.this.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.schedule.arn
}
