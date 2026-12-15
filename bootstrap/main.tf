# Bootstrap: creates ONLY the Terraform state bucket. Run by hand, once, with
# local state (the *.tfstate files are git-ignored). Everything else lives in ../infra.
terraform {
  required_version = ">= 1.10"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 6.0" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
}

variable "region" {
  type    = string
  default = "af-south-1"
}

variable "force_destroy" {
  description = "Allow `terraform destroy` to delete a non-empty state bucket. Leave false until you are finished with the project."
  type        = bool
  default     = false
}

provider "aws" {
  region = var.region # credentials come from AWS_PROFILE, never from this file
  default_tags {
    tags = { Project = "HydroGuard", Component = "tf-state" }
  }
}

# Bucket names are global; a random suffix avoids clashes without putting the
# account ID in the repo.
resource "random_id" "suffix" {
  byte_length = 4
}

resource "aws_s3_bucket" "state" {
  #checkov:skip=CKV2_AWS_62:nothing consumes bucket events; a consumer would add SNS, SQS or Lambda resources (cost and scope)
  #checkov:skip=CKV_AWS_144:replication adds a second bucket and storage (cost); single-Region project, the dashboard is rebuilt from git and the state bucket is versioned
  #checkov:skip=CKV_AWS_145:buckets use SSE-S3 (AWS-owned keys); customer-managed KMS keys are excluded by the project rules (cost)
  #checkov:skip=CKV_AWS_18:access-log buckets add storage and requests (cost); planned for production
  bucket        = "hydroguard-tfstate-${random_id.suffix.hex}"
  force_destroy = var.force_destroy
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled"
  }
}

# SSE-S3 (AWS-owned keys). No customer-managed keys anywhere in this project.
resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "state" {
  bucket     = aws_s3_bucket.state.id
  depends_on = [aws_s3_bucket_versioning.state]
  rule {
    id     = "expire-old-state-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

data "aws_iam_policy_document" "tls_only" {
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"]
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

resource "aws_s3_bucket_policy" "state" {
  bucket     = aws_s3_bucket.state.id
  policy     = data.aws_iam_policy_document.tls_only.json
  depends_on = [aws_s3_bucket_public_access_block.state]
}

output "state_bucket" {
  description = "Put this in infra/backend.hcl (git-ignored): bucket = \"<this value>\""
  value       = aws_s3_bucket.state.bucket
}
