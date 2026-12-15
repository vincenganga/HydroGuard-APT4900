output "function_name" { value = aws_lambda_function.this.function_name }
output "rule_name" { value = aws_cloudwatch_event_rule.schedule.name }
output "log_group" { value = aws_cloudwatch_log_group.this.name }
