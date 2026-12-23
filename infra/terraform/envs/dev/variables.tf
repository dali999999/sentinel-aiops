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

variable "kubernetes_version" {
  description = "Version de Kubernetes. null = dernière proposée par OVH."
  type        = string
  default     = null
}

variable "admin_cidrs" {
  description = "Vos IP autorisées sur l'API Kubernetes (passées par -var au moment du plan)."
  type        = list(string)
  default     = []
}
