# Evaluation Lambda, stream trigger and SES sender identity
# (FR-06..FR-09, NFR-05, NFR-10, NFR-17).

resource "aws_cloudwatch_log_group" "this" {
  #checkov:skip=CKV_AWS_158:customer-managed KMS keys are excluded by the project rules; CloudWatch encrypts log data at rest by default
  #checkov:skip=CKV_AWS_338:7-day retention keeps CloudWatch Logs inside the free allowance
  name              = "/aws/lambda/${var.project}-evaluation"
  retention_in_days = 7
}

# The SES "From" address. Sandbox: you must click the verification email.
# Subscriber addresses are verified by scripts/add_subscribers.sh, NOT here.
resource "aws_ses_email_identity" "sender" {
  email = var.sender_address
}

data "aws_caller_identity" "current" {}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

# NFR-10 / NFR-17: this is the ONLY role that can read the subscribers table.
data "aws_iam_policy_document" "permissions" {
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.this.arn}:*"]
  }
  statement {
    sid       = "ReadReadingsStream"
    actions   = ["dynamodb:DescribeStream", "dynamodb:GetRecords", "dynamodb:GetShardIterator"]
    resources = [var.readings_stream]
  }
  # AWS's managed Lambda DynamoDB-stream policy also grants ListStreams on "*".
  # Read-only, no data access. UNVERIFIED whether a narrower resource works.
  statement {
    sid       = "ListStreams"
    actions   = ["dynamodb:ListStreams"]
    resources = ["*"]
  }
  statement {
    sid       = "ReadThreshold"
    actions   = ["dynamodb:GetItem"]
    resources = [var.thresholds_arn]
  }
  statement {
    sid       = "AlertHistory"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem"]
    resources = [var.alerts_arn]
  }
  statement {
    sid       = "ReadSubscribers"
    actions   = ["dynamodb:Query"]
    resources = [var.subscribers_arn]
  }
  # SES sandbox: a send is authorised against the sender identity AND each
  # recipient identity, so a policy limited to the sender's ARN lets only the
  # sender's own address receive mail (observed in testing; the AWS docs I
  # found do not state it). Resource is therefore every identity in THIS
  # account and Region, and the ses:FromAddress condition keeps the "From"
  # address fixed. Action stays ses:SendEmail only. Once SES is out of the
  # sandbox this can be narrowed back to the sender identity (D-23).
  statement {
    sid       = "SendFromTheSenderToVerifiedIdentities"
    actions   = ["ses:SendEmail"]
    resources = ["arn:aws:ses:${var.region}:${data.aws_caller_identity.current.account_id}:identity/*"]
    condition {
      test     = "StringEquals"
      variable = "ses:FromAddress"
      values   = [var.sender_address]
    }
  }
}

resource "aws_iam_role" "this" {
  name               = "${var.project}-evaluation"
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
  function_name    = "${var.project}-evaluation"
  role             = aws_iam_role.this.arn
  runtime          = "python3.13"
  handler          = "evaluation.handler.lambda_handler"
  filename         = var.package_path
  source_code_hash = var.package_hash
  timeout          = 30 # room for paced SES sends (1/s in the sandbox) and bounded retries
  memory_size      = 256

  environment {
    variables = {
      THRESHOLDS_TABLE  = var.thresholds_name
      ALERTS_TABLE      = var.alerts_name
      SUBSCRIBERS_TABLE = var.subscribers_name
      SENDER_ADDRESS    = var.sender_address
      LOCATION_NAME     = var.location_name
      TEST_MODE         = tostring(var.test_mode)
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.this.name
  }

  depends_on = [aws_iam_role_policy.this]
}

# Stream trigger: INSERT only, one record per invocation.
# Retry/age limits: the stream keeps data 24 h and the defaults retry until it
# expires, which could send a flood alert hours late. Two retries and a 10-minute
# maximum age (two schedule cycles) mean a stale reading is dropped, not alerted.
resource "aws_lambda_event_source_mapping" "readings" {
  event_source_arn                   = var.readings_stream
  function_name                      = aws_lambda_function.this.arn
  starting_position                  = "LATEST"
  batch_size                         = 1
  maximum_batching_window_in_seconds = 0
  maximum_retry_attempts             = 2
  maximum_record_age_in_seconds      = 600
  parallelization_factor             = 1

  filter_criteria {
    filter {
      pattern = jsonencode({ eventName = ["INSERT"] })
    }
  }

  depends_on = [aws_iam_role_policy.this]
}
