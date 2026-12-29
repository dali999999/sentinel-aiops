terraform {
  required_version = ">= 1.10" # le verrou natif S3 (use_lockfile) existe depuis la 1.10

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
  }

  # State stocké dans l'Object Storage OVH (compatible S3).
  # bucket, region et endpoint sont fournis par backend.hcl (non commité).
  backend "s3" {
    key = "envs/dev/terraform.tfstate"

    # Verrou : un fichier .tflock créé par écriture conditionnelle.
    # Empêche deux Terraform (votre poste et la CI) d'écrire le state en même temps.
    use_lockfile = true

    # Désactive les vérifications propres à AWS
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_s3_checksum            = true
    use_path_style              = true
  }
}

provider "ovh" {
  endpoint = "ovh-eu"
}
