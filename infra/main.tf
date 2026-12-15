# One zip holds all function code; each Lambda picks its own handler.
data "archive_file" "lambda" {
  type        = "zip"
  source_dir  = "${path.root}/../src"
  output_path = "${path.root}/lambda_package.zip" # *.zip is git-ignored
  excludes    = ["__pycache__"]
}

module "cost" {
  source                      = "./modules/cost"
  project                     = var.project
  budget_limit_usd            = var.budget_limit_usd
  billing_alarm_threshold_usd = var.billing_alarm_threshold_usd
  notification_email          = var.notification_email
  providers = {
    aws           = aws
    aws.us_east_1 = aws.us_east_1
  }
}

module "data" {
  source              = "./modules/data"
  project             = var.project
  location_id         = var.location_id
  initial_threshold_m = var.initial_threshold_m
}

module "ingestion" {
  source           = "./modules/ingestion"
  project          = var.project
  location_id      = var.location_id
  sim_seed         = var.sim_seed
  schedule_enabled = var.schedule_enabled
  schedule_until   = var.schedule_until
  readings_arn     = module.data.readings_arn
  readings_name    = module.data.readings_name
  package_path     = data.archive_file.lambda.output_path
  package_hash     = data.archive_file.lambda.output_base64sha256
}

module "alerting" {
  source           = "./modules/alerting"
  region           = var.region
  project          = var.project
  location_name    = var.location_name
  sender_address   = var.sender_address
  test_mode        = var.test_mode
  readings_stream  = module.data.readings_stream_arn
  thresholds_arn   = module.data.thresholds_arn
  thresholds_name  = module.data.thresholds_name
  alerts_arn       = module.data.alerts_arn
  alerts_name      = module.data.alerts_name
  subscribers_arn  = module.data.subscribers_arn
  subscribers_name = module.data.subscribers_name
  package_path     = data.archive_file.lambda.output_path
  package_hash     = data.archive_file.lambda.output_base64sha256
}

# ---- Increment 2: dashboard layer ------------------------------------------------------
# Staged apply: (1) module.dashboard (hosting) first, then (2) everything else. See README.

module "dashboard" {
  source      = "./modules/dashboard"
  project     = var.project
  region      = var.region
  price_class = var.cloudfront_price_class
}

module "auth" {
  source                     = "./modules/auth"
  project                    = var.project
  region                     = var.region
  callback_url               = "${module.dashboard.site_url}/"
  enable_admin_password_auth = var.enable_test_auth_flow
}

module "api" {
  source              = "./modules/api"
  project             = var.project
  region              = var.region
  location_id         = var.location_id
  package_path        = data.archive_file.lambda.output_path
  package_hash        = data.archive_file.lambda.output_base64sha256
  readings_name       = module.data.readings_name
  readings_arn        = module.data.readings_arn
  alerts_name         = module.data.alerts_name
  alerts_arn          = module.data.alerts_arn
  thresholds_name     = module.data.thresholds_name
  thresholds_arn      = module.data.thresholds_arn
  min_threshold_m     = var.min_threshold_m
  max_threshold_m     = var.max_threshold_m
  cors_origin         = module.dashboard.site_url # CORS pinned to the CloudFront domain, never "*"
  user_pool_arn       = module.auth.user_pool_arn
  throttle_rate       = var.api_throttle_rate
  throttle_burst      = var.api_throttle_burst
  put_throttle_rate   = var.api_put_throttle_rate
  put_throttle_burst  = var.api_put_throttle_burst
  stale_after_minutes = var.stale_after_minutes
}

module "site_content" {
  source           = "./modules/site_content"
  bucket_name      = module.dashboard.bucket_name
  site_dir         = "${path.root}/../dashboard"
  region           = var.region
  api_url          = module.api.api_url
  user_pool_id     = module.auth.user_pool_id
  client_id        = module.auth.client_id
  hosted_ui_domain = module.auth.hosted_ui_domain
}
