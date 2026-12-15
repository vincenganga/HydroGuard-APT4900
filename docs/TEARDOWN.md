# Teardown: stop all charges

Order matters. Use `AWS_PROFILE=hydroguard` (run `aws sso login --profile hydroguard` first).

1. **Stop the schedule** (stops invocations immediately):
   set `schedule_enabled = false` and `terraform -chdir=infra apply`, or go straight to step 3.
2. **Remove subscribers and their SES identities** (they are NOT in Terraform state, so destroy will not remove them):
   `scripts/remove_subscribers.sh --all`
3. **Destroy the application stack** (you run it; I never do):
   `terraform -chdir=infra destroy`
   Removes the tables (data is deleted), Lambdas, log groups, rule, IAM roles, SES sender identity, budget, billing alarm and SNS topic.
4. **Things Terraform will not remove or may leave behind**
   - SES identities created by `add_subscribers.sh` (step 2 handles them).
   - The pending SNS email subscription, if you never confirmed it (it disappears with the topic).
   - The Terraform state bucket (created by `bootstrap/`): keep it until step 3 has finished, then
     `terraform -chdir=bootstrap apply -var force_destroy=true` followed by `terraform -chdir=bootstrap destroy`.
     (A bucket with versioned state is not empty; `force_destroy` empties it first.)
   - Your manual "zero-spend" budget, the IAM Identity Center instance, Organizations and the old KMS keys are not part of this project and are never touched.
   - `infra/lambda_package.zip`, `.terraform/` and local `*.tfstate*` are local files: delete them if you wish.
5. **Check:** in the console, confirm no HydroGuard resources remain in `af-south-1` and `us-east-1`, and watch Cost Explorer for a day.
6. Your local `subscribers.local.csv` is yours to delete; it is git-ignored.
