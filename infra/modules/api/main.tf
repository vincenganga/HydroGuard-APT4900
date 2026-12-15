# API Lambda + REST API (FR-10..FR-14, NFR-10, NFR-13, NFR-17).
#
# Every data method uses the Cognito authoriser with NO scopes, so API Gateway expects
# the ID token (which carries cognito:groups). Missing, malformed and expired tokens are
# rejected by API Gateway before the Lambda runs. The only unauthenticated methods are the
# CORS preflight OPTIONS ones: a browser cannot attach a token to a preflight, they are
# MOCK integrations with no backend and return no data.
# No API keys, no usage plans, no custom domain, no WAF, no X-Ray, no caching.

resource "aws_cloudwatch_log_group" "this" {
  #checkov:skip=CKV_AWS_158:customer-managed KMS keys are excluded by the project rules; CloudWatch encrypts log data at rest by default
  #checkov:skip=CKV_AWS_338:7-day retention keeps CloudWatch Logs inside the free allowance
  name              = "/aws/lambda/${var.project}-api"
  retention_in_days = 7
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

# NFR-10 / NFR-17: Query on readings and alerts; GetItem + UpdateItem on thresholds ONLY.
# No access to the subscribers table, no SES.
data "aws_iam_policy_document" "permissions" {
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.this.arn}:*"]
  }
  statement {
    sid       = "ReadReadingsAndAlerts"
    actions   = ["dynamodb:Query"]
    resources = [var.readings_arn, var.alerts_arn]
  }
  statement {
    sid       = "ReadAndChangeThreshold"
    actions   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
    resources = [var.thresholds_arn]
  }
}

resource "aws_iam_role" "this" {
  name               = "${var.project}-api"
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
  function_name    = "${var.project}-api"
  role             = aws_iam_role.this.arn
  runtime          = "python3.13"
  handler          = "api.handler.lambda_handler"
  filename         = var.package_path
  source_code_hash = var.package_hash
  timeout          = 10
  memory_size      = 128

  environment {
    variables = {
      READINGS_TABLE      = var.readings_name
      ALERTS_TABLE        = var.alerts_name
      THRESHOLDS_TABLE    = var.thresholds_name
      LOCATION_ID         = var.location_id
      CORS_ORIGIN         = var.cors_origin
      MIN_THRESHOLD_M     = var.min_threshold_m
      MAX_THRESHOLD_M     = var.max_threshold_m
      STALE_AFTER_MINUTES = tostring(var.stale_after_minutes)
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.this.name
  }

  depends_on = [aws_iam_role_policy.this]
}

resource "aws_api_gateway_rest_api" "this" {
  name        = "${var.project}-api"
  description = "HydroGuard dashboard API (Cognito-protected)"
  endpoint_configuration {
    types = ["REGIONAL"] # edge-optimised would add its own CloudFront distribution
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_api_gateway_authorizer" "cognito" {
  name            = "${var.project}-cognito"
  rest_api_id     = aws_api_gateway_rest_api.this.id
  type            = "COGNITO_USER_POOLS"
  provider_arns   = [var.user_pool_arn]
  identity_source = "method.request.header.Authorization"
}

resource "aws_api_gateway_resource" "readings" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_rest_api.this.root_resource_id
  path_part   = "readings"
}

resource "aws_api_gateway_resource" "latest" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_resource.readings.id
  path_part   = "latest"
}

resource "aws_api_gateway_resource" "alerts" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_rest_api.this.root_resource_id
  path_part   = "alerts"
}

resource "aws_api_gateway_resource" "threshold" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_rest_api.this.root_resource_id
  path_part   = "threshold"
}

locals {
  data_methods = {
    "readings-GET"  = { resource_id = aws_api_gateway_resource.readings.id, http_method = "GET" }
    "latest-GET"    = { resource_id = aws_api_gateway_resource.latest.id, http_method = "GET" }
    "alerts-GET"    = { resource_id = aws_api_gateway_resource.alerts.id, http_method = "GET" }
    "threshold-GET" = { resource_id = aws_api_gateway_resource.threshold.id, http_method = "GET" }
    "threshold-PUT" = { resource_id = aws_api_gateway_resource.threshold.id, http_method = "PUT" }
  }
  cors_resources = {
    readings  = aws_api_gateway_resource.readings.id
    latest    = aws_api_gateway_resource.latest.id
    alerts    = aws_api_gateway_resource.alerts.id
    threshold = aws_api_gateway_resource.threshold.id
  }
}

# Every data method: Cognito authoriser, no scopes (=> ID token), Lambda proxy integration.
resource "aws_api_gateway_method" "data" {
  #checkov:skip=CKV2_AWS_53:requests are validated in the Lambda (AccessGuard, ThresholdPolicy, limit and hours checks) with unit tests; API Gateway models would duplicate that. Planned
  for_each      = local.data_methods
  rest_api_id   = aws_api_gateway_rest_api.this.id
  resource_id   = each.value.resource_id
  http_method   = each.value.http_method
  authorization = "COGNITO_USER_POOLS"
  authorizer_id = aws_api_gateway_authorizer.cognito.id
}

resource "aws_api_gateway_integration" "data" {
  for_each                = local.data_methods
  rest_api_id             = aws_api_gateway_rest_api.this.id
  resource_id             = each.value.resource_id
  http_method             = aws_api_gateway_method.data[each.key].http_method
  integration_http_method = "POST"
  type                    = "AWS_PROXY"
  uri                     = aws_lambda_function.this.invoke_arn
}

resource "aws_lambda_permission" "apigw" {
  statement_id  = "AllowApiGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.this.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.this.execution_arn}/${var.stage_name}/*/*"
}

# CORS preflight (OPTIONS): MOCK, no backend, no data. Pinned to the CloudFront origin.
resource "aws_api_gateway_method" "options" {
  #checkov:skip=CKV2_AWS_53:requests are validated in the Lambda (AccessGuard, ThresholdPolicy, limit and hours checks) with unit tests; API Gateway models would duplicate that. Planned
  for_each      = local.cors_resources
  rest_api_id   = aws_api_gateway_rest_api.this.id
  resource_id   = each.value
  http_method   = "OPTIONS"
  authorization = "NONE"
}

resource "aws_api_gateway_integration" "options" {
  for_each    = local.cors_resources
  rest_api_id = aws_api_gateway_rest_api.this.id
  resource_id = each.value
  http_method = aws_api_gateway_method.options[each.key].http_method
  type        = "MOCK"
  request_templates = {
    "application/json" = jsonencode({ statusCode = 200 })
  }
}

resource "aws_api_gateway_method_response" "options" {
  for_each    = local.cors_resources
  rest_api_id = aws_api_gateway_rest_api.this.id
  resource_id = each.value
  http_method = aws_api_gateway_method.options[each.key].http_method
  status_code = "200"
  response_parameters = {
    "method.response.header.Access-Control-Allow-Origin"  = true
    "method.response.header.Access-Control-Allow-Methods" = true
    "method.response.header.Access-Control-Allow-Headers" = true
  }
}

resource "aws_api_gateway_integration_response" "options" {
  for_each    = local.cors_resources
  rest_api_id = aws_api_gateway_rest_api.this.id
  resource_id = each.value
  http_method = aws_api_gateway_method.options[each.key].http_method
  status_code = aws_api_gateway_method_response.options[each.key].status_code
  response_parameters = {
    "method.response.header.Access-Control-Allow-Origin"  = "'${var.cors_origin}'"
    "method.response.header.Access-Control-Allow-Methods" = "'GET,PUT,OPTIONS'"
    "method.response.header.Access-Control-Allow-Headers" = "'Authorization,Content-Type'"
  }
}

# Without these, a 401/403 from API Gateway itself (bad token) has no CORS header and the
# browser cannot read it, so the dashboard could not tell "sign in again" from a network error.
resource "aws_api_gateway_gateway_response" "default_4xx" {
  rest_api_id   = aws_api_gateway_rest_api.this.id
  response_type = "DEFAULT_4XX"
  response_parameters = {
    "gatewayresponse.header.Access-Control-Allow-Origin" = "'${var.cors_origin}'"
  }

  # API Gateway adds its own default body template ({"message": ...}) to these responses, so
  # every plan showed a cosmetic in-place change. The template is not managed here; the CORS
  # header above is, and is unchanged.
  lifecycle {
    ignore_changes = [response_templates]
  }
}

resource "aws_api_gateway_gateway_response" "default_5xx" {
  rest_api_id   = aws_api_gateway_rest_api.this.id
  response_type = "DEFAULT_5XX"
  response_parameters = {
    "gatewayresponse.header.Access-Control-Allow-Origin" = "'${var.cors_origin}'"
  }

  # API Gateway adds its own default body template ({"message": ...}) to these responses, so
  # every plan showed a cosmetic in-place change. The template is not managed here; the CORS
  # header above is, and is unchanged.
  lifecycle {
    ignore_changes = [response_templates]
  }
}

resource "aws_api_gateway_deployment" "this" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  triggers = {
    redeployment = sha1(jsonencode([
      [for m in aws_api_gateway_method.data : m.id],
      [for i in aws_api_gateway_integration.data : i.id],
      [for m in aws_api_gateway_method.options : m.id],
      [for r in aws_api_gateway_integration_response.options : r.id],
      aws_api_gateway_authorizer.cognito.id,
      aws_api_gateway_gateway_response.default_4xx.id,
      aws_api_gateway_gateway_response.default_5xx.id,
      var.cors_origin,
    ]))
  }
  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_api_gateway_stage" "this" {
  #checkov:skip=CKV2_AWS_29:WAF is a paid service excluded by the project rules; the API is Cognito-protected and throttled
  #checkov:skip=CKV2_AWS_4:stage logging needs an account-level CloudWatch role and ingests logs (cost); Lambda logs with 7-day retention record requests
  #checkov:skip=CKV2_AWS_51:client certificates authenticate the API to an HTTP backend; the backend here is a Lambda proxy integration
  #checkov:skip=CKV_AWS_120:an API cache cluster is billed hourly (cost) and responses are Cache-Control no-store by design
  #checkov:skip=CKV_AWS_73:X-Ray is excluded by the project rules (cost)
  #checkov:skip=CKV_AWS_76:access logging needs an account-level CloudWatch role and ingests logs (cost); planned
  rest_api_id   = aws_api_gateway_rest_api.this.id
  deployment_id = aws_api_gateway_deployment.this.id
  stage_name    = var.stage_name
}

# NFR-13: throttling set in Terraform. Stage-wide limits, and a tighter one for the only
# write method. (The account-wide default for Cape Town is 2,500 requests/second.)
resource "aws_api_gateway_method_settings" "all" {
  #checkov:skip=CKV_AWS_225:an API cache cluster is billed hourly (cost); responses are Cache-Control no-store by design
  rest_api_id = aws_api_gateway_rest_api.this.id
  stage_name  = aws_api_gateway_stage.this.stage_name
  method_path = "*/*"
  settings {
    throttling_rate_limit  = var.throttle_rate
    throttling_burst_limit = var.throttle_burst
  }
}

resource "aws_api_gateway_method_settings" "put_threshold" {
  #checkov:skip=CKV_AWS_225:an API cache cluster is billed hourly (cost); responses are Cache-Control no-store by design
  rest_api_id = aws_api_gateway_rest_api.this.id
  stage_name  = aws_api_gateway_stage.this.stage_name
  method_path = "threshold/PUT"
  settings {
    throttling_rate_limit  = var.put_throttle_rate
    throttling_burst_limit = var.put_throttle_burst
  }
  depends_on = [aws_api_gateway_method_settings.all]
}
