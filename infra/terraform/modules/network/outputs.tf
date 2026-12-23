output "network_id" {
  description = "ID du réseau privé."
  value       = ovh_cloud_network_private_vrack.this.id
}

output "subnet_id" {
  description = "ID du sous-réseau des nœuds."
  value       = ovh_cloud_network_private_vrack_subnet.nodes.id
}

output "gateway_id" {
  description = "ID de la Gateway."
  value       = ovh_cloud_gateway.this.id
}

output "egress_ip" {
  description = "IP publique unique par laquelle sort le trafic du sous-réseau."
  value       = ovh_cloud_gateway.this.current_state.external_ip
}
