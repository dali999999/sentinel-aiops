# Réseau privé vRack : isolé d'Internet
resource "ovh_cloud_network_private_vrack" "this" {
  service_name = var.service_name
  name         = "${var.name_prefix}-net"
  region       = var.region
  vlan_id      = var.vlan_id

}

# Sous-réseau des nœuds : .1 = Gateway, .100 à .200 = DHCP
resource "ovh_cloud_network_private_vrack_subnet" "nodes" {
  service_name = var.service_name
  network_id   = ovh_cloud_network_private_vrack.this.id
  name         = "${var.name_prefix}-nodes"
  region       = var.region
  cidr         = var.subnet_cidr
  gateway_ip   = cidrhost(var.subnet_cidr, 1)
  dhcp_enabled = true

  allocation_pools = [
    {
      start = cidrhost(var.subnet_cidr, 100)
      end   = cidrhost(var.subnet_cidr, 200)
    },
  ]

}

# Gateway managée : seule sortie vers Internet du sous-réseau
resource "ovh_cloud_gateway" "this" {
  service_name = var.service_name
  name         = "${var.name_prefix}-gw"
  region       = var.region

  external_gateway = {
    enabled = true
    model   = var.gateway_model
  }

  subnet_ids = [ovh_cloud_network_private_vrack_subnet.nodes.id]
}
