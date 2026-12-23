variable "trusted_principal_arn" {
  description = "ARN da identidade que roda a ferramenta (role do SSO, da VM ou da conta de gerenciamento)."
  type        = string
}

variable "create_executor" {
  description = "Cria a role executor (remediação, Bloco B). Deixe false até usar remediação."
  type        = bool
  default     = false
}

variable "executor_external_id" {
  description = "ExternalId exigido para assumir a executor (SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID)."
  type        = string
  default     = ""
  sensitive   = true

  validation {
    condition     = var.executor_external_id == "" || length(var.executor_external_id) >= 16
    error_message = "Use um ExternalId com pelo menos 16 caracteres."
  }
}

variable "protected_tag_key" {
  description = "Mesma chave de remediation.protected_tag_key na config."
  type        = string
  default     = "finops:protected"
}
