# Cost guards (NFR-08). Built first.
terraform {
  required_providers {
    aws = {
      source                = "hashicorp/aws"
      configuration_aliases = [aws.us_east_1]
    }
  }
}

# AWS Budgets: a budget WITHOUT actions is free (only action-enabled budgets
# beyond the first two are billed). Notification only - no `action` resources.
resource "aws_budgets_budget" "monthly" {
  name         = "${var.project}-monthly-strict"
  budget_type  = "COST"
  time_unit    = "MONTHLY"
  limit_amount = var.budget_limit_usd
  limit_unit   = "USD"

  cost_types {
    include_credit = false # credits must not hide real spend (K-01)
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.notification_email]
  }
}

# ADDITION TO THE DESIGN: a billing alarm needs a notification target, so this
# creates one SNS topic (us-east-1) with an email subscription. The alarm also
# needs "Receive CloudWatch billing alerts" turned on in Billing preferences.
resource "aws_sns_topic" "billing" {
  #checkov:skip=CKV_AWS_26:SNS encryption needs a KMS key and customer-managed keys are excluded by the project rules; the topic carries only billing-alarm text
  provider = aws.us_east_1
  name     = "${var.project}-billing-alarm"
}

resource "aws_sns_topic_subscription" "billing_email" {
  provider  = aws.us_east_1
  topic_arn = aws_sns_topic.billing.arn
  protocol  = "email" # you must click the confirmation email
  endpoint  = var.notification_email
}

resource "aws_cloudwatch_metric_alarm" "billing" {
  provider            = aws.us_east_1
  alarm_name          = "${var.project}-estimated-charges"
  alarm_description   = "Estimated AWS charges reached the threshold"
  namespace           = "AWS/Billing"
  metric_name         = "EstimatedCharges"
  dimensions          = { Currency = "USD" }
  statistic           = "Maximum"
  period              = 21600 # billing metrics update a few times a day
  evaluation_periods  = 1
  threshold           = var.billing_alarm_threshold_usd
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.billing.arn]
}
