# Dashboard HOSTING: private S3 bucket + CloudFront with Origin Access Control
# (NFR-11, NFR-12). Deployed first (stage 1) so any CloudFront problem shows early.
#
# * Bucket: Block Public Access fully on, owner-enforced, SSE-S3, TLS-only, readable
#   only by THIS distribution (OAC). Never public.
# * Origin = the bucket's REGIONAL domain name (af-south-1 is an opt-in Region).
# * Pay-as-you-go only: no flat-rate plan, no WAF, no custom domain, no ACM.

data "aws_caller_identity" "current" {}

locals {
  # Bucket names are global; derive a stable suffix without writing the account ID anywhere.
  suffix = substr(sha256(data.aws_caller_identity.current.account_id), 0, 8)
  origin = "dashboard-bucket"
}

resource "aws_s3_bucket" "site" {
  #checkov:skip=CKV2_AWS_61:dashboard bucket has no versioning (objects are rebuilt from git by Terraform) so there are no old versions to expire
  #checkov:skip=CKV2_AWS_62:nothing consumes bucket events; a consumer would add SNS, SQS or Lambda resources (cost and scope)
  #checkov:skip=CKV_AWS_144:replication adds a second bucket and storage (cost); single-Region project, the dashboard is rebuilt from git and the state bucket is versioned
  #checkov:skip=CKV_AWS_145:buckets use SSE-S3 (AWS-owned keys); customer-managed KMS keys are excluded by the project rules (cost)
  #checkov:skip=CKV_AWS_18:access-log buckets add storage and requests (cost); planned for production
  #checkov:skip=CKV_AWS_21:dashboard objects are Terraform-managed from git; versions would only add storage (the state bucket is versioned)
  bucket        = "${var.project}-dashboard-${local.suffix}"
  force_destroy = true # all objects are Terraform-managed, so teardown can empty it
}

resource "aws_s3_bucket_public_access_block" "site" {
  bucket                  = aws_s3_bucket.site.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "site" {
  bucket = aws_s3_bucket.site.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

# SSE-S3 (AWS-owned keys). OAC can read these; no customer-managed keys anywhere.
resource "aws_s3_bucket_server_side_encryption_configuration" "site" {
  bucket = aws_s3_bucket.site.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_cloudfront_origin_access_control" "site" {
  name                              = "${var.project}-dashboard-oac"
  description                       = "CloudFront signs its requests to the private dashboard bucket"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# Managed policy: nothing is cached at the edge, so a new dashboard or config.js is
# live at once. The site is a few small files; the S3 request cost is negligible.
data "aws_cloudfront_cache_policy" "disabled" {
  name = "Managed-CachingDisabled"
}

# The only network calls the page makes are to its own origin, the API and the Cognito domain.
# Wildcards are used for those two hosts because their exact names depend on resources
# created after this one (and would make a dependency cycle).
resource "aws_cloudfront_response_headers_policy" "security" {
  #checkov:skip=CKV_AWS_259:HSTS is enforced for one year with includeSubdomains; the preload directive only makes sense for an owned apex domain, not a cloudfront.net name
  name    = "${var.project}-dashboard-security"
  comment = "Security headers for the dashboard (S-08 / ZAP baseline)"

  security_headers_config {
    content_security_policy {
      content_security_policy = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self' https://*.execute-api.${var.region}.amazonaws.com https://*.auth.${var.region}.amazoncognito.com; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
      override                = true
    }
    content_type_options {
      override = true
    }
    frame_options {
      frame_option = "DENY"
      override     = true
    }
    referrer_policy {
      referrer_policy = "no-referrer"
      override        = true
    }
    strict_transport_security {
      access_control_max_age_sec = 31536000
      include_subdomains         = true
      override                   = true
    }
  }
}

# Price class: PriceClass_200 adds the South Africa / Kenya (Nairobi) edge locations to
# North America and Europe, so Kenyan staff are served from Africa, not Europe. Our traffic is
# far inside CloudFront's always-free 1 TB and 10M requests a month, so the class does not
# change the bill; it only changes latency. PriceClass_100 would be cheaper per GB beyond the
# free tier but serves Kenya from Europe/US.
resource "aws_cloudfront_distribution" "site" {
  #checkov:skip=CKV2_AWS_42:a custom certificate needs ACM and a custom domain, both excluded by the project rules; the default CloudFront certificate is used
  #checkov:skip=CKV2_AWS_47:WAF is a paid service excluded by the project rules (and there is no Java in this system)
  #checkov:skip=CKV_AWS_174:the default cloudfront.net certificate does not let you choose the TLS floor; a custom certificate needs ACM and a custom domain, excluded by the project rules. Open item in docs/SECURITY_REVIEW.md
  #checkov:skip=CKV_AWS_310:a single S3 origin; failover needs a second bucket and Region (cost)
  #checkov:skip=CKV_AWS_374:staff may sign in from anywhere; access is controlled by Cognito, not by country
  #checkov:skip=CKV_AWS_68:WAF is a paid service excluded by the project rules
  #checkov:skip=CKV_AWS_86:a log bucket adds storage and requests (cost); planned for production
  enabled             = true
  is_ipv6_enabled     = true
  comment             = "${var.project} dashboard"
  default_root_object = "index.html"
  price_class         = var.price_class
  http_version        = "http2"

  origin {
    domain_name              = aws_s3_bucket.site.bucket_regional_domain_name # regional, not the global S3 name
    origin_id                = local.origin
    origin_access_control_id = aws_cloudfront_origin_access_control.site.id
  }

  default_cache_behavior {
    target_origin_id           = local.origin
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.disabled.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.security.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  # The default *.cloudfront.net certificate (HTTPS only). No ACM, no custom domain.
  viewer_certificate {
    cloudfront_default_certificate = true
  }
}

data "aws_iam_policy_document" "bucket" {
  statement {
    sid       = "AllowThisDistributionToRead"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.site.arn}/*"]
    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.site.arn]
    }
  }
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.site.arn, "${aws_s3_bucket.site.arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "site" {
  bucket     = aws_s3_bucket.site.id
  policy     = data.aws_iam_policy_document.bucket.json
  depends_on = [aws_s3_bucket_public_access_block.site]
}
