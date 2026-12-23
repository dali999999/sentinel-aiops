variable "service_name" {
  description = "ID du projet Public Cloud OVH (fourni par TF_VAR_service_name)."
  type        = string
}

variable "storage_region" {
  description = "Région de l'Object Storage."
  type        = string
  default     = "GRA"
}

variable "bucket_name" {
  description = "Nom du bucket. Doit être unique chez OVH (ex. sentinel-tfstate-dali-2026)."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$", var.bucket_name))
    error_message = "3 à 63 caractères : minuscules, chiffres et tirets, sans tiret au début ni à la fin."
  }
}
