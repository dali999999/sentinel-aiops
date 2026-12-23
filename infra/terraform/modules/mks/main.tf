# Cluster Kubernetes managé, plan Free : control plane gratuit, géré par OVH
resource "ovh_cloud_project_kube" "this" {
  service_name       = var.service_name
  name               = "${var.name_prefix}-mks"
  region             = var.region
  plan               = "free"
  version            = var.kubernetes_version
  private_network_id = var.network_id
  nodes_subnet_id    = var.nodes_subnet_id
  update_policy      = "MINIMAL_DOWNTIME"

  # Le trafic sortant des nœuds passe par le réseau privé (donc la Gateway)
  private_network_configuration {
    default_vrack_gateway              = ""
    private_network_routing_as_default = true
  }
}

# Groupe de nœuds (les serveurs qui exécutent les conteneurs)
resource "ovh_cloud_project_kube_nodepool" "workers" {
  service_name   = var.service_name
  kube_id        = ovh_cloud_project_kube.this.id
  name           = "workers"
  flavor_name    = var.node_flavor
  desired_nodes  = var.node_count
  min_nodes      = var.node_count
  max_nodes      = var.node_max
  autoscale      = false
  monthly_billed = false
}

# Accès à l'API Kubernetes limité à vos IP + l'IP de sortie des nœuds
resource "ovh_cloud_project_kube_iprestrictions" "api" {
  count = length(var.admin_cidrs) > 0 ? 1 : 0

  service_name = var.service_name
  kube_id      = ovh_cloud_project_kube.this.id
  ips          = distinct(concat(var.admin_cidrs, ["${var.egress_ip}/32"]))

  # OVH refuse de modifier le cluster pendant qu'un node pool change d'état :
  # on impose donc un ordre (créée après le node pool, détruite avant lui).
  depends_on = [ovh_cloud_project_kube_nodepool.workers]
}
