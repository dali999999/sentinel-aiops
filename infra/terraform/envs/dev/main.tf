locals {
  name_prefix = "sentinel-${var.environment}"
}

module "network" {
  source = "../../modules/network"

  service_name  = var.service_name
  region        = var.region
  name_prefix   = local.name_prefix
  vlan_id       = 100
  subnet_cidr   = "10.10.0.0/24"
  gateway_model = "S"
}

module "mks" {
  source = "../../modules/mks"

  service_name       = var.service_name
  region             = var.region
  name_prefix        = local.name_prefix
  kubernetes_version = var.kubernetes_version
  network_id         = module.network.network_id
  nodes_subnet_id    = module.network.subnet_id
  egress_ip          = module.network.egress_ip
  node_flavor        = "b3-8"
  node_count         = 2
  node_max           = 3
  admin_cidrs        = var.admin_cidrs

  # La Gateway doit exister avant le cluster (exemple officiel OVH)
  depends_on = [module.network]
}
