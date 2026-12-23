variable "service_name" {
  description = "ID du projet Public Cloud OVH."
  type        = string
}

variable "region" {
  description = "Région OVH du cluster (ex. GRA11)."
  type        = string
}

variable "name_prefix" {
  description = "Préfixe des noms de ressources."
  type        = string
}

variable "kubernetes_version" {
  description = "Version de Kubernetes (ex. \"1.34\"). null = dernière version proposée par OVH."
  type        = string
  default     = null
}

variable "network_id" {
  description = "ID du réseau privé."
  type        = string
}

variable "nodes_subnet_id" {
  description = "ID du sous-réseau des nœuds."
  type        = string
}

variable "egress_ip" {
  description = "IP de sortie de la Gateway, autorisée sur l'API Kubernetes."
  type        = string
}

variable "node_flavor" {
  description = "Gabarit des nœuds."
  type        = string
  default     = "b3-8"
}

variable "node_count" {
  description = "Nombre de nœuds."
  type        = number
  default     = 2
}

variable "node_max" {
  description = "Plafond de nœuds (garde-fou budgétaire)."
  type        = number
  default     = 3

  validation {
    condition     = var.node_max <= 4
    error_message = "Plus de 4 nœuds dépasserait le budget du projet."
  }
}

variable "admin_cidrs" {
  description = "IP autorisées sur l'API Kubernetes (votre IP en /32). Liste vide = API ouverte à tous."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for c in var.admin_cidrs : can(cidrhost(c, 0))])
    error_message = "Chaque entrée doit être un CIDR valide (ex. 196.203.10.20/32). La détection de votre IP a peut-être échoué."
  }
}
