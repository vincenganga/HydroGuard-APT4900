output "user_pool_id" { value = aws_cognito_user_pool.staff.id }
output "user_pool_arn" { value = aws_cognito_user_pool.staff.arn }
output "client_id" { value = aws_cognito_user_pool_client.dashboard.id }
output "hosted_ui_domain" { value = "${aws_cognito_user_pool_domain.this.domain}.auth.${var.region}.amazoncognito.com" }
