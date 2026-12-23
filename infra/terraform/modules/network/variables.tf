variable "service_name" {
  description = "ID du projet Public Cloud OVH."
  type        = string
}

variable "region" {
  description = "Région OVH (ex. GRA11)."
  type        = string
}

variable "name_prefix" {
  description = "Préfixe des noms de ressources (ex. sentinel-dev)."
  type        = string
}

variable "vlan_id" {
  description = "VLAN du réseau vRack (un VLAN différent par environnement)."
  type        = number
}

variable "subnet_cidr" {
  description = "Plage d'adresses du sous-réseau."
  type        = string

  validation {
    condition     = can(cidrhost(var.subnet_cidr, 0))
    error_message = "subnet_cidr doit être un CIDR valide, par exemple 10.10.0.0/24."
  }
}

variable "gateway_model" {
  description = "Taille de la Gateway (S suffit pour ce projet)."
  type        = string
  default     = "S"
}
