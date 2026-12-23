terraform {
  required_version = ">= 1.6"

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
  }
}

# Les identifiants sont lus dans les variables d'environnement OVH_* (fichier .env)
provider "ovh" {
  endpoint = "ovh-eu"
}

