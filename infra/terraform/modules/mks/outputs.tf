output "cluster_id" {
  value = ovh_cloud_project_kube.this.id
}

output "kubernetes_version" {
  value = ovh_cloud_project_kube.this.version
}

output "kubeconfig" {
  value     = ovh_cloud_project_kube.this.kubeconfig
  sensitive = true
}
