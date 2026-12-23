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
