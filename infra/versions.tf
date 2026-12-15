terraform {
  required_version = ">= 1.10" # S3-native state locking (use_lockfile)

  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.0" }
    archive = { source = "hashicorp/archive", version = "~> 2.7" }
  }

  # Partial configuration: the bucket name comes from backend.hcl (git-ignored)
  #   terraform init -backend-config=backend.hcl
  backend "s3" {
    key          = "hydroguard/terraform.tfstate"
    region       = "af-south-1"
    use_lockfile = true # native S3 locking, no DynamoDB lock table
    encrypt      = true
  }
}

# Credentials come from the standard environment (AWS_PROFILE=hydroguard).
provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "HydroGuard" }
  }
}

# Billing metrics exist only in us-east-1.
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"
  default_tags {
    tags = { Project = "HydroGuard" }
  }
}
