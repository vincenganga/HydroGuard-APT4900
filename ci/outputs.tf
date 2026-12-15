# Put these in GitHub (Settings > Secrets and variables > Actions > Secrets): they contain the account ID,
# so they are secrets, not repository variables. Nothing here is committed.
output "plan_role_arn" { value = aws_iam_role.plan.arn }
output "apply_role_arn" { value = aws_iam_role.apply.arn }
output "apply_trusted_subject" { value = local.apply_subject }
output "plan_trusted_subjects" { value = local.plan_subjects }
