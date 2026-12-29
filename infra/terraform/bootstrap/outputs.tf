output "bucket_name" {
  value = ovh_cloud_storage_object_bucket.tfstate.name
}

output "s3_endpoint" {
  value = "https://s3.${lower(var.storage_region)}.io.cloud.ovh.net"
}

output "s3_region" {
  value = lower(var.storage_region)
}

output "s3_access_key_id" {
  value     = ovh_cloud_project_user_s3_credential.tfstate.access_key_id
  sensitive = true
}

output "s3_secret_access_key" {
  value     = ovh_cloud_project_user_s3_credential.tfstate.secret_access_key
  sensitive = true
}

output "ci_s3_access_key_id" {
  value     = ovh_cloud_project_user_s3_credential.ci.access_key_id
  sensitive = true
}

output "ci_s3_secret_access_key" {
  value     = ovh_cloud_project_user_s3_credential.ci.secret_access_key
  sensitive = true
}
