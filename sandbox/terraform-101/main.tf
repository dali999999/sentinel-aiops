terraform {
  required_providers {
    local = {
      source  = "hashicorp/local"
      version = "~> 2.5"
    }
  }
}

variable "environment" {
  description = "Nom de l'environnement"
  type        = string
  default     = "dev"
}

variable "node_count" {
  description = "Nombre de nœuds (simulés)"
  type        = number
  default     = 2
}

resource "local_file" "cluster" {
  filename = "${path.module}/cluster-${var.environment}.txt"
  content  = "Cluster sentinel-${var.environment} avec ${var.node_count} nœuds\n"
}

output "fichier_cree" {
  value = local_file.cluster.filename
}
