variable "service_name" {
  description = "ID du projet Public Cloud OVH (fourni par TF_VAR_service_name)."
  type        = string
}

variable "environment" {
  description = "Nom de l'environnement."
  type        = string
  default     = "dev"
}

variable "region" {
  description = "Région OVH de l'environnement."
  type        = string
  default     = "GRA11"
}
