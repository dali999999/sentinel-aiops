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

# --- Observabilité (étape 5) ------------------------------------------------------
# Les métriques (Mimir), logs (Loki) et traces (Tempo) survivent à la destruction
# du cluster : ils sont écrits dans ces buckets persistants.

locals {
  obs_buckets = toset(["mimir", "loki", "tempo"])
}

# Utilisateur dédié : il ne pourra accéder qu'à ces 3 buckets (politique ci-dessous)
resource "ovh_cloud_project_user" "obs" {
  service_name = var.service_name
  description  = "sentinel - observabilite (Mimir, Loki, Tempo)"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "obs" {
  service_name = var.service_name
  user_id      = ovh_cloud_project_user.obs.id
}

resource "ovh_cloud_storage_object_bucket" "obs" {
  for_each      = local.obs_buckets
  service_name  = var.service_name
  name          = "${var.obs_bucket_prefix}-${each.key}"
  region        = var.storage_region
  owner_user_id = ovh_cloud_project_user.obs.id

  encryption = {
    algorithm = "AES256"
  }

  tags = {
    project = "sentinel"
    usage   = "observabilite-${each.key}"
  }
}

# La durée de conservation des données est gérée par Mimir, Loki et Tempo eux-mêmes
# (ils savent quels fichiers sont liés entre eux). Le bucket ne fait que nettoyer
# les envois interrompus, qui sinon resteraient facturés.
resource "ovh_cloud_storage_object_bucket_lifecycle" "obs" {
  for_each     = local.obs_buckets
  service_name = var.service_name
  bucket_id    = ovh_cloud_storage_object_bucket.obs[each.key].id
  rules = [
    {
      id     = "envois-interrompus"
      status = "ENABLED"
      abort_incomplete_multipart_upload = {
        days_after_initiation = 2
      }
    }
  ]
}

# Moindre privilège : lecture et écriture sur ces 3 buckets, et rien d'autre
# (pas le bucket du state Terraform, ni aucun autre bucket du projet)
resource "ovh_cloud_project_user_s3_policy" "obs" {
  service_name = var.service_name
  user_id      = ovh_cloud_project_user.obs.id
  policy = jsonencode({
    Statement = [{
      Sid    = "ObservabiliteRW"
      Effect = "Allow"
      Action = [
        "s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket",
        "s3:ListMultipartUploadParts", "s3:ListBucketMultipartUploads",
        "s3:AbortMultipartUpload", "s3:GetBucketLocation",
      ]
      Resource = flatten([
        for b in local.obs_buckets : [
          "arn:aws:s3:::${var.obs_bucket_prefix}-${b}",
          "arn:aws:s3:::${var.obs_bucket_prefix}-${b}/*",
        ]
      ])
    }]
  })
}
