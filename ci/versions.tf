terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }

  # Same private state bucket as the application, but a DIFFERENT key: the CI roles can reach only
  # the application's state key, never this one (so CI cannot change its own permissions).
  # Partial configuration: terraform init -backend-config=backend.hcl   (bucket = "...", git-ignored)
  backend "s3" {
    key          = "hydroguard/ci.tfstate"
    region       = "af-south-1"
    use_lockfile = true
    encrypt      = true
  }
}

# Run by hand with your own sign-in (AWS_PROFILE=hydroguard). Never run by CI.
provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "HydroGuard", Component = "ci" }
  }
}
