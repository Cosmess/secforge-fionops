# Mesmas políticas JSON do pacote (um só lugar para editar). A chave de proteção é
# trocada pela da variável, para casar com remediation.protected_tag_key.

locals {
  reader_policy   = file("${path.module}/../reader-policy.json")
  executor_policy = replace(file("${path.module}/../executor-policy.json"), "finops:protected", var.protected_tag_key)
}

resource "aws_iam_role" "reader" {
  name                 = "secforge-finops-reader"
  description          = "SecForge FinOps - somente leitura."
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "ToolPrincipal"
      Effect    = "Allow"
      Principal = { AWS = var.trusted_principal_arn }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "reader" {
  name   = "secforge-finops-reader"
  role   = aws_iam_role.reader.id
  policy = local.reader_policy
}

resource "aws_iam_role" "executor" {
  count                = var.create_executor ? 1 : 0
  name                 = "secforge-finops-executor"
  description          = "SecForge FinOps - playbooks aprovados; nunca altera a tag de proteção."
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "ToolPrincipal"
      Effect    = "Allow"
      Principal = { AWS = var.trusted_principal_arn }
      Action    = "sts:AssumeRole"
      Condition = { StringEquals = { "sts:ExternalId" = var.executor_external_id } }
    }]
  })

  lifecycle {
    precondition {
      condition     = length(var.executor_external_id) >= 16
      error_message = "executor_external_id é obrigatório quando create_executor é true."
    }
  }
}

resource "aws_iam_role_policy" "executor" {
  count  = var.create_executor ? 1 : 0
  name   = "secforge-finops-executor"
  role   = aws_iam_role.executor[0].id
  policy = local.executor_policy
}
