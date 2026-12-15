output "api_url" { value = aws_api_gateway_stage.this.invoke_url }
output "function_name" { value = aws_lambda_function.this.function_name }
output "log_group" { value = aws_cloudwatch_log_group.this.name }
output "rest_api_id" { value = aws_api_gateway_rest_api.this.id }
