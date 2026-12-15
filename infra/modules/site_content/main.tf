# Uploads the dashboard files and the generated config.js into the private bucket.
# Everything here is public information (the page is public to anyone who can sign in):
# API URL, user pool ID, app client ID, hosted-UI domain, Region. NEVER secrets.

locals {
  # dashboard/*.html|js|css (config.js is generated below; *.example.js is documentation only)
  files = toset([for f in fileset(var.site_dir, "*") : f if f != "config.js" && !endswith(f, ".example.js")])

  content_types = {
    html = "text/html; charset=utf-8"
    js   = "application/javascript"
    css  = "text/css; charset=utf-8"
    svg  = "image/svg+xml"
    png  = "image/png"
    ico  = "image/x-icon"
  }

  config_js = "window.HYDROGUARD_CONFIG = ${jsonencode({
    apiUrl         = var.api_url
    userPoolId     = var.user_pool_id
    clientId       = var.client_id
    hostedUiDomain = var.hosted_ui_domain
    region         = var.region
  })};\n"
}

resource "aws_s3_object" "static" {
  for_each      = local.files
  bucket        = var.bucket_name
  key           = each.value
  source        = "${var.site_dir}/${each.value}"
  etag          = filemd5("${var.site_dir}/${each.value}")
  content_type  = lookup(local.content_types, reverse(split(".", each.value))[0], "application/octet-stream")
  cache_control = "no-cache"
}

resource "aws_s3_object" "config" {
  bucket        = var.bucket_name
  key           = "config.js"
  content       = local.config_js
  etag          = md5(local.config_js)
  content_type  = "application/javascript"
  cache_control = "no-cache"
}
