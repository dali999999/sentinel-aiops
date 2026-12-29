# Utilisateur technique qui ne peut manipuler que l'Object Storage
resource "ovh_cloud_project_user" "tfstate" {
  service_name = var.service_name
  description  = "sentinel - acces au bucket du state Terraform"
  role_names   = ["objectstore_operator"]
}

# Clés S3 de cet utilisateur (utilisées par Terraform pour lire/écrire le state)
resource "ovh_cloud_project_user_s3_credential" "tfstate" {
  service_name = var.service_name
  user_id      = ovh_cloud_project_user.tfstate.id
}

# Bucket du state : versionné et chiffré (API v2 d'OVH)
resource "ovh_cloud_storage_object_bucket" "tfstate" {
  service_name  = var.service_name
  name          = var.bucket_name
  region        = var.storage_region
  owner_user_id = ovh_cloud_project_user.tfstate.id

  versioning = {
    status = "ENABLED"
  }

  encryption = {
    algorithm = "AES256"
  }

  tags = {
    project = "sentinel"
    usage   = "terraform-state"
  }

  # Garde-fou : Terraform refusera de détruire ce bucket
  lifecycle {
    prevent_destroy = true
  }
}

# 2e paire de clés S3, réservée à la CI (destruction nocturne).
# Révocable seule, sans toucher aux clés du poste de travail.
resource "ovh_cloud_project_user_s3_credential" "ci" {
  service_name = var.service_name
  user_id      = ovh_cloud_project_user.tfstate.id
}
