output "reader_role_arn" {
  value = aws_iam_role.reader.arn
}

output "executor_role_arn" {
  value = var.create_executor ? aws_iam_role.executor[0].arn : null
}
