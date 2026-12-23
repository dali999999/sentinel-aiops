output "environment" {
  value = var.environment
}

output "network_id" {
  value = module.network.network_id
}

output "subnet_id" {
  value = module.network.subnet_id
}

output "egress_ip" {
  description = "IP publique de sortie des futurs nœuds."
  value       = module.network.egress_ip
}

output "cluster_id" {
  value = module.mks.cluster_id
}

output "kubernetes_version" {
  value = module.mks.kubernetes_version
}

output "kubeconfig" {
  value     = module.mks.kubeconfig
  sensitive = true
}
